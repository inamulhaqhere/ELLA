"""Asynchronous deep-research agent.

A job runs on its own asyncio task: search, fetch, extract, synthesise, save.
Progress is published as frames the HUD renders in the RESEARCH // ACTIVE
widget. Nothing is invented: if there is no search provider or the network
refuses, the job says exactly that and still stores what it managed to read.
"""
from __future__ import annotations

import asyncio
import json
import math
import os
import re
import time
import uuid
from collections import Counter
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Any, Awaitable, Callable
from urllib.parse import urljoin, urlparse

import httpx

from . import llm, websearch
from .models import (
    BarChart, BarDatum, BlocksPayload, MarkdownNote, MediaEmbed, MetricKpi,
    NotesRail, SourceRef, Block,
)
from .store import Store

SEARX = os.environ.get("ELLA_SEARX_URL", "").rstrip("/")
USER_AGENT = "ELLA-HUD/1.0 (+research; contact: local)"
MAX_SOURCES = 6
FETCH_TIMEOUT = 12.0

Emit = Callable[[dict[str, Any]], Awaitable[None]]


class _Text(HTMLParser):
    SKIP = {"script", "style", "noscript", "svg", "head", "nav", "footer", "form"}

    def __init__(self) -> None:
        super().__init__()
        self.title = ""
        self._in_title = False
        self._skip = 0
        self.chunks: list[str] = []
        self.main: list[str] = []
        self._main = 0
        self.og_image = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self.SKIP:
            self._skip += 1
        if tag in ("main", "article"):
            self._main += 1
        if tag == "title":
            self._in_title = True
        if tag == "meta":
            a = dict(attrs)
            if a.get("property") == "og:image" and a.get("content"):
                self.og_image = a["content"] or ""

    def handle_endtag(self, tag: str) -> None:
        if tag in self.SKIP and self._skip:
            self._skip -= 1
        if tag in ("main", "article") and self._main:
            self._main -= 1
        if tag == "title":
            self._in_title = False

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title += data
            return
        if self._skip:
            return
        t = data.strip()
        if len(t) > 2:
            self.chunks.append(t)
            if self._main:
                self.main.append(t)


def html_to_text(html: str) -> tuple[str, str, str]:
    p = _Text()
    try:
        p.feed(html)
    except Exception:
        pass
    body = p.main if sum(len(x) for x in p.main) > 600 else p.chunks
    text = re.sub(r"\s+", " ", " ".join(body)).strip()
    return p.title.strip(), text, p.og_image


def short_title(title: str, limit: int = 64) -> str:
    """Page titles are often "Page · Site · Site"; keep the head, it reads better
    in a rail and never overflows a narrow tile."""
    head = title.split(" · ")[0].split(" | ")[0].strip()
    return (head or title.strip())[:limit]


def sentences(text: str, limit: int = 400) -> list[str]:
    parts = re.split(r"(?<=[.!?])\s+", text)
    out = []
    for s in parts:
        s = s.strip()
        if 40 <= len(s) <= 320:
            out.append(s)
        elif len(s) > 320:
            out.append(s[:320].rsplit(" ", 1)[0] + "…")
        if len(out) >= limit:
            break
    return out


BOILER = (
    "skip to content", "sign in", "sign up", "you signed in", "you signed out",
    "dismiss alert", "navigation menu", "learn more", "{{ message }}", "cookie",
    "privacy policy", "terms of service", "all rights reserved", "download for",
    "install in cli", "see plans", "open in", "search code", "switched accounts",
    "another tab or window", "bring in the tools", "decide what ships",
    "you can’t perform that action", "enable javascript", "browser support",
    "contact sales", "view pricing", "start a free trial", "request a demo",
)


def _clean_bullet(s: str) -> str:
    s = re.sub(r"\s+", " ", s).strip()
    return s


def extractive_summary(text: str, query: str, n: int = 5) -> list[str]:
    """Term-frequency sentence ranking. Deterministic, no invention."""
    qterms = {w.lower() for w in re.findall(r"[a-zA-Z]{4,}", query)}
    cand = sentences(text)
    if not cand:
        return []
    freq = Counter(w.lower() for w in re.findall(r"[a-zA-Z]{4,}", text))
    scored = []
    for i, s in enumerate(cand):
        words = re.findall(r"[a-zA-Z]{4,}", s.lower())
        if not words:
            continue
        score = sum(freq[w] for w in words) / math.sqrt(len(words))
        score += 1.6 * sum(1 for w in words if w in qterms)
        score -= i * 0.05
        scored.append((score, i, s))
    scored.sort(reverse=True)
    def mentions(s: str) -> bool:
        low = s.lower()
        return any(t in low for t in qterms) if qterms else False
    with_terms = [x for x in scored if mentions(x[2]) and not any(b in x[2].lower() for b in BOILER)]
    if len(with_terms) >= 2:
        scored = with_terms + [x for x in scored if x not in with_terms]
    keep: list[tuple[float, int, str]] = []
    # Sentences that mention the query first; then fill with the rest, skipping
    # navigation boilerplate so a card never reads like a menu dump.
    for score, i, s in scored:
        low = s.lower()
        if len(s) > 40 and not any(b in low for b in BOILER):
            keep.append((score, i, s))
        if len(keep) >= n:
            break
    if not keep:
        keep = [(sc, ix, st) for sc, ix, st in scored[:n]]
    chosen = sorted(keep, key=lambda x: x[1])
    return [_clean_bullet(s) for _, _, s in chosen]


@dataclass
class Job:
    id: str
    session: str
    topic: str
    version: int = 1
    status: str = "queued"
    started_at: float = field(default_factory=time.time)
    progress: float = 0.0
    detail: str = ""
    sources: list[SourceRef] = field(default_factory=list)
    blocks: list[dict[str, Any]] = field(default_factory=list)
    task: asyncio.Task | None = None
    cancelled: bool = False


class ResearchManager:
    def __init__(self, store: Store, publish: Callable[[str, dict[str, Any]], None]) -> None:
        self.store = store
        self.publish = publish
        self.jobs: dict[str, Job] = {}
        self.active: dict[str, str] = {}  # session -> job id

    # ── public ──────────────────────────────────────────────
    def start(self, session: str, topic: str, emit: Emit, version: int = 1) -> Job:
        job = Job(id=uuid.uuid4().hex[:12], session=session, topic=topic, version=version)
        self.jobs[job.id] = job
        self.active[session] = job.id
        job.task = asyncio.create_task(self._run(job, emit))
        return job

    def cancel(self, session: str) -> bool:
        jid = self.active.get(session)
        if not jid:
            return False
        job = self.jobs.get(jid)
        if job and job.task:
            job.cancelled = True
            job.task.cancel()
            return True
        return False

    def info(self, job: Job) -> dict[str, Any]:
        return {
            "job_id": job.id,
            "topic": job.topic,
            "status": job.status,
            "version": job.version,
            "started_at": job.started_at,
            "elapsed_ms": int((time.time() - job.started_at) * 1000),
            "blocks": len(job.blocks),
            "sources": len(job.sources),
            "progress": round(job.progress, 3),
            "detail": job.detail,
        }

    # ── pipeline ────────────────────────────────────────────
    async def _step(self, job: Job, emit: Emit, status: str, progress: float, detail: str) -> None:
        job.status = status
        job.progress = progress
        job.detail = detail
        try:
            await emit({"type": "research.progress", "job": self.info(job)})
        except Exception:
            pass

    async def _run(self, job: Job, emit: Emit) -> None:
        try:
            await self._step(job, emit, "searching", 0.05, "querying search")
            results, notes = await self._search(job.topic)
            if job.cancelled:
                return
            await self._step(job, emit, "reading", 0.2, f"{len(results)} candidates")
            pages = await self._fetch_all(job, results)
            if job.cancelled:
                return
            await self._step(job, emit, "synthesizing", 0.6, f"read {len(pages)} pages")
            blocks, spoken, summary = await self._synthesize(job, pages, notes)
            if job.cancelled:
                return
            job.blocks = [b.model_dump() for b in blocks]
            report_id = "r" + uuid.uuid4().hex[:10]
            await self.store.save_report(
                {
                    "id": report_id, "session_id": job.session, "topic": job.topic,
                    "status": "done", "spoken": spoken, "summary": summary,
                    "created_at": job.started_at,
                },
                job.blocks, job.sources and [s.model_dump() for s in job.sources] or [],
            )
            job.status = "done"
            job.progress = 1.0
            job.detail = "saved to library"
            await emit({
                "type": "research.done",
                "job": self.info(job),
                "report": {
                    "report_id": report_id,
                    "title": job.topic,
                    "blocks": job.blocks,
                    "spoken": spoken,
                },
            })
        except asyncio.CancelledError:
            job.status = "cancelled"
            raise
        except Exception as exc:
            job.status = "failed"
            job.detail = f"{type(exc).__name__}: {exc}"
            try:
                await emit({"type": "research.progress", "job": self.info(job)})
            except Exception:
                pass
        finally:
            if self.active.get(job.session) == job.id:
                self.active.pop(job.session, None)

    async def _search(self, topic: str) -> tuple[list[dict[str, str]], list[str]]:
        notes: list[str] = []
        results: list[dict[str, str]] = []
        # URLs pasted straight into the ask are authoritative sources.
        for url in re.findall(r"https?://[^\s,]+", topic):
            results.append({"url": url, "title": urlparse(url).netloc, "snippet": ""})
        query = re.sub(r"https?://[^\s,]+", " ", topic).strip() or topic
        if SEARX:
            try:
                async with httpx.AsyncClient(timeout=FETCH_TIMEOUT) as c:
                    r = await c.get(f"{SEARX}/search", params={"q": query, "format": "json"},
                                    headers={"user-agent": USER_AGENT})
                    r.raise_for_status()
                    for item in r.json().get("results", [])[:MAX_SOURCES]:
                        if item.get("url"):
                            results.append({"url": item["url"], "title": item.get("title", ""),
                                            "snippet": item.get("content", "")})
            except Exception as exc:
                notes.append(f"search provider unreachable ({type(exc).__name__})")
        else:
            # No SearX box configured: use the key-less fallback so research is
            # never dead on arrival.
            found = await websearch.search(query, MAX_SOURCES)
            for item in found.get("results") or []:
                results.append({"url": item["url"], "title": item.get("title", ""),
                                "snippet": item.get("snippet", "")})
            notes.extend(found.get("notes") or [])
        seen: set[str] = set()
        uniq = []
        for r in results:
            u = r["url"].split("#")[0]
            if u in seen:
                continue
            seen.add(u)
            uniq.append(r)
        return uniq[:MAX_SOURCES], notes

    async def _fetch_all(self, job: Job, results: list[dict[str, str]]) -> list[dict[str, Any]]:
        pages: list[dict[str, Any]] = []

        async def one(i: int, item: dict[str, str]):
            try:
                async with httpx.AsyncClient(timeout=FETCH_TIMEOUT, follow_redirects=True,
                                             headers={"user-agent": USER_AGENT}) as c:
                    r = await c.get(item["url"])
                    r.raise_for_status()
                    ctype = r.headers.get("content-type", "")
                    if "html" not in ctype and "text" not in ctype:
                        return
                    title, text, og = html_to_text(r.text[:400_000])
                    if len(text) < 200:
                        return
                    domain = urlparse(str(r.url)).netloc
                    pages.append({
                        "n": i + 1, "url": str(r.url), "title": title or item.get("title") or domain,
                        "text": text, "og": urljoin(str(r.url), og) if og else "", "domain": domain,
                    })
            except Exception:
                return

        await asyncio.gather(*(one(i, it) for i, it in enumerate(results)))
        pages.sort(key=lambda p: p["n"])
        for p in pages:
            job.sources.append(SourceRef(n=p["n"], title=short_title(p["title"]), url=p["url"], domain=p["domain"]))
        return pages

    async def _synthesize(self, job: Job, pages: list[dict[str, Any]], notes: list[str]) -> tuple[list[Block], str, str]:
        blocks: list[Block] = []
        stitch = " ".join(p["text"][:8000] for p in pages[:4])
        bullets = extractive_summary(stitch, job.topic, 5) if pages else []
        summary = " ".join(bullets)[:600]

        if llm.configured() and pages:
            prompt = (
                "Summarise these fetched pages into 3-5 short bullets. Only use facts present "
                "below. Return JSON {bullets:[..], spoken:'1-2 sentences'}.\n\n" + stitch[:9000]
            )
            raw = await llm.chat(
                [{"role": "system", "content": "You are a precise research summariser."},
                 {"role": "user", "content": prompt}],
                temperature=0.2, json_mode=True,
            )
            parsed = llm.parse_json(raw) or {}
            if parsed.get("bullets"):
                bullets = [str(b)[:280] for b in parsed["bullets"]][:5]
                summary = " ".join(bullets)[:600]

        if bullets:
            blocks.append(MarkdownNote(
                id="note-synthesis", title="SYNTHESIS", body=bullets,
                tone="cyan", span=2,
            ))
        else:
            reason = "; ".join(notes) if notes else "no readable pages"
            blocks.append(MarkdownNote(
                id="note-empty", title="NO SOURCES READ", tone="crimson", span=2,
                body=[f"Research stopped: {reason}.", "Nothing is reported here that was not fetched."],
            ))

        words = sum(len(p["text"].split()) for p in pages)
        blocks.append(MetricKpi(id="kpi-sources", label="SOURCES READ", value=str(len(pages)), context=job.topic[:80]))
        blocks.append(MetricKpi(id="kpi-words", label="WORDS SCANNED", value=f"{words:,}", context="extracted text"))
        if pages:
            bars = [BarDatum(label=p["domain"][:18], value=float(len(p["text"].split()))) for p in pages[:8]]
            blocks.append(BarChart(
                id="chart-volume", title="TEXT VOLUME BY SOURCE", bars=bars,
                x_label="source", y_label="words", span=2,
                footnote="Words of body text extracted per source.",
            ))
        for p in pages[:3]:
            if p.get("og"):
                blocks.append(MediaEmbed(id=f"media-{p['n']}", title=short_title(p["title"]), url=p["og"],
                                         kind="image", alt=p["title"][:100], credit=p["domain"]))
        notes_lines = []
        for p in pages:
            notes_lines.append(f"[{p['n']}] {short_title(p['title'])} — {extractive_summary(p['text'], job.topic, 2)[0][:180] if extractive_summary(p['text'], job.topic, 2) else ''}")
        notes_lines += notes
        blocks.append(NotesRail(id="rail", title="NOTES", notes=notes_lines, sources=job.sources, span=1))

        if pages:
            spoken = f"Done, boss. Read {len(pages)} sources on {job.topic[:60]}. Highlights are on the board."
        else:
            spoken = "Could not read anything on that — the network refused every source. Want the URL, or a search provider?"
        return blocks, spoken, summary
