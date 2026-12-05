"""Key-less web search and page reading for the server side.

SearX stays the preferred engine when ELLA_SEARX_URL is set; this module is the
zero-config fallback, so deep research and the `web_search` tool work on a
machine where nobody configured a search key.

Sources: DuckDuckGo's HTML endpoint (no key) and the Wikipedia search API.
Neither is invoked with credentials, and results are plain data handed back to
the model with their URLs so a claim can be checked.
"""

from __future__ import annotations

import html
import json
import re
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

import httpx

UA = "ELLA/1.0 (+local assistant)"
TIMEOUT = 12.0
MAX_TEXT = 6000


def tagfree(raw: str) -> str:
    raw = re.sub(r"(?is)<(script|style|noscript|template|svg).*?</\1>", " ", raw or "")
    raw = re.sub(r"(?s)<[^>]+>", " ", raw)
    return re.sub(r"\s+", " ", html.unescape(raw)).strip()


def _clean_ddg_url(href: str) -> str:
    """DuckDuckGo wraps results as //duckduckgo.com/l/?uddg=<target>."""
    if href.startswith("//"):
        href = "https:" + href
    try:
        u = urlparse(href)
    except ValueError:
        return ""
    if u.netloc.endswith("duckduckgo.com") and u.path.startswith("/l/"):
        target = parse_qs(u.query).get("uddg", [""])[0]
        return unquote(target)
    return href if u.scheme in ("http", "https") else ""


async def duckduckgo(query: str, limit: int = 5) -> list[dict[str, str]]:
    async with httpx.AsyncClient(timeout=TIMEOUT, follow_redirects=True,
                                 headers={"user-agent": UA}) as c:
        r = await c.get("https://html.duckduckgo.com/html/", params={"q": query})
        r.raise_for_status()
        body = r.text
    out: list[dict[str, str]] = []
    blocks = re.findall(r'(?is)<a[^>]+class="[^"]*result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>'
                        r'.*?(?:class="[^"]*result__snippet"[^>]*>(.*?)</(?:a|div)>)?', body)
    for href, title, snippet in blocks:
        url = _clean_ddg_url(html.unescape(href))
        if not url:
            continue
        out.append({"url": url, "title": tagfree(title)[:160], "snippet": tagfree(snippet or "")[:300],
                    "source": "duckduckgo"})
        if len(out) >= limit:
            break
    return out


async def wikipedia(query: str, limit: int = 3) -> list[dict[str, str]]:
    async with httpx.AsyncClient(timeout=TIMEOUT,
                                 headers={"user-agent": UA}) as c:
        r = await c.get("https://en.wikipedia.org/w/api.php",
                        params={"action": "query", "list": "search", "srsearch": query,
                                "srlimit": limit, "format": "json"})
        r.raise_for_status()
        data = r.json()
    out = []
    for row in (data.get("query") or {}).get("search") or []:
        title = row.get("title") or ""
        out.append({
            "url": "https://en.wikipedia.org/wiki/" + title.replace(" ", "_"),
            "title": title[:160],
            "snippet": tagfree(row.get("snippet") or "")[:300],
            "source": "wikipedia",
        })
    return out


async def search(query: str, limit: int = 5) -> dict[str, Any]:
    """Merged results. Never raises: a dead source is reported, not fatal."""
    q = (query or "").strip()[:300]
    if not q:
        return {"ok": False, "query": q, "results": [], "notes": ["empty query"]}
    notes: list[str] = []
    rows: list[dict[str, str]] = []
    for name, fn in (("duckduckgo", duckduckgo), ("wikipedia", wikipedia)):
        try:
            rows.extend(await fn(q, limit))
        except Exception as exc:  # network, DNS, parse
            notes.append(f"{name} unavailable ({type(exc).__name__})")
    seen: set[str] = set()
    results: list[dict[str, str]] = []
    for row in rows:
        url = row["url"].split("#")[0]
        if not url or url in seen:
            continue
        seen.add(url)
        results.append(row)
        if len(results) >= limit:
            break
    return {"ok": bool(results), "query": q, "results": results, "notes": notes}


async def read(url: str) -> dict[str, Any]:
    if not str(url).startswith(("http://", "https://")):
        return {"ok": False, "reason": "only http(s) URLs are readable"}
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT, follow_redirects=True,
                                     headers={"user-agent": UA}) as c:
            r = await c.get(url)
            r.raise_for_status()
            ctype = r.headers.get("content-type", "")
            if "json" in ctype:
                text = json.dumps(r.json())[:MAX_TEXT]
            elif "html" in ctype or "text" in ctype or not ctype:
                text = tagfree(r.text[:400_000])[:MAX_TEXT]
            else:
                return {"ok": False, "reason": f"unsupported content-type {ctype}"}
        return {"ok": bool(text), "url": str(r.url), "text": text}
    except Exception as exc:
        return {"ok": False, "url": url, "reason": f"{type(exc).__name__}: {str(exc)[:160]}"}
