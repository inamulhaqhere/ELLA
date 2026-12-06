"""Fifty advanced capabilities behind one registry.

Each entry is a small, honest piece of work: text analysis, code and time
helpers, file forensics, safety checks and planning maths. Nothing here calls
out to the internet, and nothing pretends: a capability that cannot run on the
arguments given raises and says why, so the panel never shows a fake result.

Contract: `CAPS[name]` holds metadata; `run(name, args)` returns JSON-able data
or raises `ValueError` with a sentence a person can read.
"""
from __future__ import annotations

import base64
import binascii
import csv
import difflib
import hashlib
import io
import json
import math
import os
import re
import secrets
import statistics
import string
import time
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parent.parent
VAR = ROOT / "var"
MAX_TEXT = 200_000

CAPS: dict[str, dict[str, Any]] = {}

STOP = set("""a an the and or but if then than that this these those of in on at to for from by with
without into over under is are was were be been being it its as not no nor so such own same too very can
will just don should now do does did doing have has had having i you he she they we me my your his her their
our us them what which who whom when where why how all any both each few more most other some only""".split())


def cap(name: str, group: str, title: str, args: str, say: str = "") -> Callable:
    """Register one capability. `args` is the one-line shape of its input."""

    def deco(fn: Callable[[dict[str, Any]], Any]) -> Callable:
        CAPS[name] = {"name": name, "group": group, "title": title, "args": args,
                      "say": say or title, "fn": fn}
        return fn

    return deco


def _text(args: dict[str, Any], key: str = "text") -> str:
    value = args.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"'{key}' must be a non-empty string")
    return value[:MAX_TEXT]


def _num(args: dict[str, Any], key: str, default: float | None = None) -> float:
    value = args.get(key, default)
    if value is None or isinstance(value, bool):
        raise ValueError(f"'{key}' must be a number")
    try:
        return float(value)
    except (TypeError, ValueError):
        raise ValueError(f"'{key}' must be a number")


def _numbers(args: dict[str, Any], key: str) -> list[float]:
    value = args.get(key)
    if isinstance(value, str):
        value = [p for p in re.split(r"[\s,;]+", value) if p]
    if not isinstance(value, list) or not value:
        raise ValueError(f"'{key}' must be a list of numbers")
    out = []
    for item in value:
        try:
            out.append(float(item))
        except (TypeError, ValueError):
            raise ValueError(f"'{key}' holds a non-number: {item!r}")
    return out


def _safe_path(raw: Any) -> Path:
    """Resolve a path the user gave, only inside the project tree."""
    if raw in (None, ""):
        return VAR
    path = Path(str(raw)).expanduser()
    if not path.is_absolute():
        path = ROOT / path
    resolved = path.resolve()
    if resolved != ROOT and ROOT not in resolved.parents:
        raise ValueError("that path is outside the project folder")
    if not resolved.exists():
        raise ValueError(f"not found: {resolved.relative_to(ROOT)}")
    return resolved


def _sentence_list(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?…])\s+|\n{2,}", text.strip())
    return [p.strip() for p in parts if p.strip()]


def _words(text: str) -> list[str]:
    return re.findall(r"[A-Za-zÀ-ÿ\u0900-\u097F']+", text.lower())


def _syllables(word: str) -> int:
    word = re.sub(r"[^a-z]", "", word.lower())
    if not word:
        return 0
    count = len(re.findall(r"[aeiouy]+", word))
    if word.endswith("e") and count > 1 and not word.endswith(("le", "ee")):
        count -= 1
    return max(1, count)


# ── text ──────────────────────────────────────────────────────────────────
@cap("tldr", "text", "TL;DR", "{text, max_sentences?}", "summarise text into the few sentences that carry it")
def tldr(args: dict[str, Any]) -> dict[str, Any]:
    text = _text(args)
    limit = max(1, min(int(_num(args, "max_sentences", 5)), 20))
    sentences = _sentence_list(text)
    if len(sentences) <= limit:
        return {"summary": " ".join(sentences), "kept": len(sentences), "of": len(sentences)}
    freq: dict[str, int] = {}
    for word in _words(text):
        if word not in STOP and len(word) > 2:
            freq[word] = freq.get(word, 0) + 1
    top = max(freq.values()) if freq else 1
    scored = []
    for index, sentence in enumerate(sentences):
        words = [w for w in _words(sentence) if w not in STOP]
        score = sum(freq.get(w, 0) / top for w in words) / (len(words) ** 0.5 or 1)
        scored.append((score, index, sentence))
    keep = sorted(sorted(scored, key=lambda s: -s[0])[:limit], key=lambda s: s[1])
    return {"summary": " ".join(s[2] for s in keep), "kept": len(keep), "of": len(sentences)}


@cap("keywords", "text", "Keywords", "{text, limit?}", "pull the terms that actually repeat")
def keywords(args: dict[str, Any]) -> dict[str, Any]:
    text = _text(args)
    limit = max(1, min(int(_num(args, "limit", 10)), 40))
    freq: dict[str, int] = {}
    for word in _words(text):
        if word in STOP or len(word) < 3:
            continue
        freq[word] = freq.get(word, 0) + 1
    ranked = sorted(freq.items(), key=lambda kv: (-kv[1], kv[0]))[:limit]
    return {"keywords": [{"word": w, "count": c} for w, c in ranked], "total_terms": len(freq)}


@cap("reading_time", "text", "Reading time", "{text, wpm?}", "how long this takes to read or say")
def reading_time(args: dict[str, Any]) -> dict[str, Any]:
    text = _text(args)
    wpm = max(60.0, _num(args, "wpm", 200))
    words = len(_words(text))
    minutes = words / wpm
    spoken = words / 140.0
    return {"words": words, "read_minutes": round(minutes, 1), "speak_minutes": round(spoken, 1),
            "label": f"{max(1, round(minutes))} min read · {max(1, round(spoken))} min said"}


@cap("sentences", "text", "Split sentences", "{text}", "break a reply into sayable clauses")
def split_sentences(args: dict[str, Any]) -> dict[str, Any]:
    text = _text(args)
    parts = _sentence_list(text)
    return {"sentences": parts, "count": len(parts)}


@cap("text_diff", "text", "Compare texts", "{a, b}", "show what changed between two versions")
def text_diff(args: dict[str, Any]) -> dict[str, Any]:
    a, b = _text(args, "a"), _text(args, "b")
    lines = list(difflib.unified_diff(a.splitlines(), b.splitlines(), lineterm="", n=2))
    added = sum(1 for line in lines if line.startswith("+") and not line.startswith("+++"))
    removed = sum(1 for line in lines if line.startswith("-") and not line.startswith("---"))
    ratio = round(difflib.SequenceMatcher(None, a, b).ratio(), 3)
    return {"diff": "\n".join(lines[2:]), "added": added, "removed": removed, "similarity": ratio}


@cap("readability", "text", "Readability", "{text}", "how hard this is to read, and who it suits")
def readability(args: dict[str, Any]) -> dict[str, Any]:
    text = _text(args)
    words = _words(text)
    sentences = _sentence_list(text) or [text]
    if not words:
        raise ValueError("no words found")
    syl = sum(_syllables(w) for w in words)
    score = 206.835 - 1.015 * (len(words) / len(sentences)) - 84.6 * (syl / len(words))
    score = round(max(0.0, min(100.0, score)), 1)
    grade = ("plain" if score >= 80 else "easy" if score >= 60 else
             "fairly hard" if score >= 40 else "difficult")
    return {"score": score, "grade": grade, "sentences": len(sentences), "words": len(words),
            "words_per_sentence": round(len(words) / len(sentences), 1)}


@cap("slugify", "text", "Slug", "{text, max?}", "a clean URL or filename from a title")
def slugify(args: dict[str, Any]) -> dict[str, Any]:
    text = _text(args)
    limit = max(4, min(int(_num(args, "max", 60)), 120))
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower().encode("ascii", "ignore").decode()).strip("-")
    slug = re.sub(r"-{2,}", "-", slug)[:limit].strip("-")
    if not slug:
        raise ValueError("nothing usable for a slug (try latin letters or digits)")
    return {"slug": slug}


@cap("redact", "text", "Redact", "{text}", "hide emails, phones and card numbers before sharing")
def redact(args: dict[str, Any]) -> dict[str, Any]:
    text = _text(args)
    found: dict[str, int] = {}

    def swap(pattern: str, label: str, repl: str) -> None:
        nonlocal text
        text, n = re.subn(pattern, repl, text)
        if n:
            found[label] = found.get(label, 0) + n

    swap(r"[\w.+-]+@[\w-]+\.[\w.]+", "email", "[email]")
    swap(r"\b(?:\d[ -]?){13,16}\b", "card", "[card]")
    swap(r"(?<!\d)(?:\+\d{1,3}[ -]?)?\d{10}(?!\d)", "phone", "[phone]")
    swap(r"\b(?:sk|pk|ghp|gho|xoxb)[_-][A-Za-z0-9_-]{10,}", "token", "[token]")
    swap(r"\b\d{4}[ -]?\d{4}[ -]?\d{4}\b", "id", "[id]")
    return {"redacted": text, "found": found, "total": sum(found.values())}


@cap("sentiment", "text", "Feeling", "{text}", "read the feeling in a line of English or Hinglish")
def sentiment(args: dict[str, Any]) -> dict[str, Any]:
    text = _text(args).lower()
    good = {"good", "great", "love", "thanks", "thank", "happy", "nice", "perfect", "acha", "achha",
            "badhiya", "shukriya", "khush", "zabardast", "best", "beautiful", "sahi", "mast"}
    bad = {"bad", "hate", "angry", "sad", "sorry", "wrong", "broken", "fail", "failed", "bura",
           "kharab", "dukh", "gussa", "late", "bekar", "problem", "error"}
    words = set(_words(text))
    pos, neg = len(words & good), len(words & bad)
    total = pos + neg
    score = 0 if total == 0 else round((pos - neg) / total, 2)
    label = "neutral" if score == 0 else "positive" if score > 0 else "negative"
    intensity = "mild" if total <= 2 else "clear" if total <= 5 else "strong"
    return {"score": score, "label": label, "intensity": intensity,
            "positive_hits": pos, "negative_hits": neg}


@cap("detect_language", "text", "Language", "{text}", "which script and language a line is in")
def detect_language(args: dict[str, Any]) -> dict[str, Any]:
    text = _text(args)
    letters = [c for c in text if c.isalpha()]
    if not letters:
        raise ValueError("no letters to judge")
    deva = sum(1 for c in letters if "\u0900" <= c <= "\u097f")
    arab = sum(1 for c in letters if "\u0600" <= c <= "\u06ff")
    latin = sum(1 for c in letters if c.isascii())
    total = len(letters)
    hinglish = {"hai", "kya", "nahi", "karo", "mera", "tum", "aap", "yaar", "acha", "kar",
                "hoon", "kaise"}
    hits_hi = len(hinglish & set(_words(text)))
    if arab / total > 0.3:
        lang, script = "ur", "arabic"
    elif deva / total > 0.3:
        lang, script = "hi", "devanagari"
    elif hits_hi >= 2:
        lang, script = "hi-Latn", "latin"
    else:
        lang, script = "en", "latin"
    return {"language": lang, "script": script,
            "confidence": round(max(deva, arab, latin) / total, 2), "hinglish_markers": hits_hi}


@cap("title_case", "text", "Title case", "{text}", "headline casing that leaves small words alone")
def title_case(args: dict[str, Any]) -> dict[str, Any]:
    text = _text(args)
    small = {"a", "an", "the", "and", "or", "but", "of", "in", "on", "at", "to", "for", "by", "with"}
    words = text.split()
    out = [w.capitalize() if i == 0 or w.lower() not in small else w.lower() for i, w in enumerate(words)]
    return {"title": " ".join(out)}


# ── code & structured data ────────────────────────────────────────────────
@cap("json_query", "code", "JSON query", "{data, path}", "pluck one value out of nested JSON by path")
def json_query(args: dict[str, Any]) -> dict[str, Any]:
    data = args.get("data")
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except json.JSONDecodeError as exc:
            raise ValueError(f"data is not JSON: {exc.msg}")
    path = str(args.get("path") or "").strip()
    node = data
    steps = [s for s in re.split(r"\.(?![^\[]*\])", path) if s] if path else []
    for step in steps:
        for name, index in re.findall(r"([^\[\]]*)(?:\[(-?\d+)\])?", step):
            if name:
                if not isinstance(node, dict) or name not in node:
                    raise ValueError(f"no key '{name}' at that level")
                node = node[name]
            if index != "":
                if not isinstance(node, list):
                    raise ValueError(f"'{name or 'value'}' is not a list")
                try:
                    node = node[int(index)]
                except IndexError:
                    raise ValueError(f"index {index} is out of range")
    return {"path": path or "(root)", "value": node}


@cap("json_pretty", "code", "Format JSON", "{text, indent?}", "make messy JSON readable, or say where it breaks")
def json_pretty(args: dict[str, Any]) -> dict[str, Any]:
    text = _text(args)
    indent = max(0, min(int(_num(args, "indent", 2)), 8))
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as exc:
        return {"ok": False, "error": f"line {exc.lineno}, column {exc.colno}: {exc.msg}"}
    return {"ok": True, "pretty": json.dumps(parsed, indent=indent, ensure_ascii=False),
            "type": type(parsed).__name__}


@cap("regex_test", "code", "Regex test", "{pattern, text, flags?}", "run a regex and show every match with groups")
def regex_test(args: dict[str, Any]) -> dict[str, Any]:
    pattern = _text(args, "pattern")
    text = _text(args)
    flags = 0
    for flag in str(args.get("flags") or ""):
        flags |= {"i": re.I, "m": re.M, "s": re.S, "x": re.X}.get(flag, 0)
    try:
        rx = re.compile(pattern, flags)
    except re.error as exc:
        raise ValueError(f"regex does not compile: {exc}")
    matches = [{"match": m.group(0), "groups": list(m.groups()), "at": m.span()[0]}
               for m in rx.finditer(text)][:200]
    return {"count": len(matches), "matches": matches}


CRON_NAMES = ["minute", "hour", "day of month", "month", "weekday"]
# Fields that may sit in front of the classic set, innermost last (cron-style).
CRON_LEADING = ["second"]


def _cron_names(count: int) -> list[str]:
    """Name the fields of a cron line of `count` fields, or say what is allowed.

    The classic five are always the last five; anything in front of them is an
    optional leading field (seconds). The counts come from the two tables, so a
    line of any other length is refused with a sentence built from them.
    """
    extra = count - len(CRON_NAMES)
    if not 0 <= extra <= len(CRON_LEADING):
        allowed = f"{len(CRON_NAMES)} fields ({' '.join(CRON_NAMES)})"
        if CRON_LEADING:
            allowed += f", optionally led by {' '.join(CRON_LEADING)}"
        raise ValueError(f"a cron line has {allowed}")
    return CRON_LEADING[-extra:] + CRON_NAMES if extra else list(CRON_NAMES)


def _cron_parts(expr: str) -> tuple[list[str], list[str]]:
    """Split a cron line into its raw fields and the name of each field."""
    fields = expr.split()
    names = _cron_names(len(fields))
    return fields, names


@cap("cron_explain", "code", "Explain cron", "{expr}", "say in words when a cron line fires")
def cron_explain(args: dict[str, Any]) -> dict[str, Any]:
    fields, names = _cron_parts(_text(args, "expr"))
    parts = []
    for field, label in zip(fields, names):
        if field == "*":
            parts.append(f"every {label}")
        elif field.startswith("*/"):
            parts.append(f"every {field[2:]} {label}s")
        elif "," in field:
            parts.append(f"{label} in {field}")
        elif "-" in field:
            parts.append(f"{label} {field}")
        else:
            parts.append(f"{label} {field}")
    return {"explain": " · ".join(parts), "fields": dict(zip(names, fields)),
            "seconds": "second" in names}


def _cron_field(field: str, low: int, high: int) -> set[int]:
    values: set[int] = set()
    for part in field.split(","):
        step = 1
        if "/" in part:
            part, _, step_raw = part.partition("/")
            step = int(step_raw)
        if part == "*":
            start, end = low, high
        elif "-" in part:
            a, _, b = part.partition("-")
            start, end = int(a), int(b)
        else:
            start = end = int(part)
        if step < 1:
            raise ValueError("step must be at least 1")
        values.update(range(start, end + 1, step))
    if any(v < low or v > high for v in values):
        raise ValueError(f"value out of range {low}-{high}")
    return values


@cap("cron_next", "code", "Next cron runs", "{expr, count?, from?}", "the next times a schedule will fire")
def cron_next(args: dict[str, Any]) -> dict[str, Any]:
    fields, names = _cron_parts(_text(args, "expr"))
    count = max(1, min(int(_num(args, "count", 5)), 50))
    # Whatever the leading fields are, they narrow the times inside a minute.
    offset = len(names) - len(CRON_NAMES)
    seconds = sorted(_cron_field(fields[0], 0, 59)) if offset else [0]
    minutes = _cron_field(fields[offset], 0, 59)
    hours = _cron_field(fields[offset + 1], 0, 23)
    days = _cron_field(fields[offset + 2], 1, 31)
    months = _cron_field(fields[offset + 3], 1, 12)
    weekdays = {0 if v == 7 else v for v in _cron_field(fields[offset + 4], 0, 7)}
    start_raw = args.get("from")
    start = (datetime.fromisoformat(str(start_raw)).replace(second=0, microsecond=0)
             if start_raw else datetime.now().replace(second=0, microsecond=0) + timedelta(minutes=1))
    found: list[str] = []
    cursor = start
    for _ in range(60 * 24 * 400):
        if len(found) >= count:
            break
        if (cursor.minute in minutes and cursor.hour in hours and cursor.day in days
                and cursor.month in months and (cursor.weekday() + 1) % 7 in weekdays):
            for second in seconds:
                found.append(cursor.replace(second=second).isoformat(
                    timespec="seconds" if offset else "minutes"))
                if len(found) >= count:
                    break
        cursor += timedelta(minutes=1)
    if not found:
        raise ValueError("that line never fires within 400 days")
    return {"next": found, "count": len(found)}


@cap("b64", "code", "Base64", "{action, text, urlsafe?}", "encode or decode base64")
def b64(args: dict[str, Any]) -> dict[str, Any]:
    action = str(args.get("action") or "encode").lower()
    text = _text(args)
    safe = bool(args.get("urlsafe"))
    try:
        if action == "encode":
            return {"result": (base64.urlsafe_b64encode if safe else base64.b64encode)(text.encode()).decode()}
        if action == "decode":
            padded = text + "=" * (-len(text) % 4)
            raw = (base64.urlsafe_b64decode if safe else base64.b64decode)(padded)
            return {"result": raw.decode("utf-8", "replace")}
    except (binascii.Error, ValueError) as exc:
        raise ValueError(f"not valid base64: {exc}")
    raise ValueError("action must be 'encode' or 'decode'")


@cap("url_codec", "code", "URL codec", "{action, text}", "encode or decode a query string value")
def url_codec(args: dict[str, Any]) -> dict[str, Any]:
    from urllib.parse import quote, unquote, unquote_plus

    action = str(args.get("action") or "encode").lower()
    text = _text(args)
    if action == "encode":
        return {"result": quote(text, safe="")}
    if action == "decode":
        return {"result": unquote(unquote_plus(text))}
    raise ValueError("action must be 'encode' or 'decode'")


@cap("jwt_decode", "code", "Decode JWT", "{token}", "read a JWT's header and claims without trusting it")
def jwt_decode(args: dict[str, Any]) -> dict[str, Any]:
    token = _text(args, "token")
    parts = token.split(".")
    if len(parts) < 2:
        raise ValueError("a JWT has three dot-separated parts")

    def part(chunk: str) -> Any:
        padded = chunk + "=" * (-len(chunk) % 4)
        return json.loads(base64.urlsafe_b64decode(padded.encode()))

    try:
        header, payload = part(parts[0]), part(parts[1])
    except (binascii.Error, json.JSONDecodeError) as exc:
        raise ValueError(f"not a readable JWT: {exc}")
    expiry = payload.get("exp")
    left = None if not isinstance(expiry, (int, float)) else int(expiry - time.time())
    return {"header": header, "claims": payload, "signed": len(parts) == 3,
            "expires_in_seconds": left, "note": "signature not verified"}


@cap("digest", "code", "Hash", "{text, algo?}", "sha256 or md5 of any text")
def digest(args: dict[str, Any]) -> dict[str, Any]:
    text = _text(args)
    algo = str(args.get("algo") or "sha256").lower()
    if algo not in {"sha256", "sha1", "sha512", "md5", "blake2b"}:
        raise ValueError("algo must be one of sha256, sha1, sha512, md5, blake2b")
    return {"algo": algo, "hex": hashlib.new(algo, text.encode()).hexdigest()}


@cap("uuid_new", "code", "New id", "{count?, version?}", "fresh ids for database rows")
def uuid_new(args: dict[str, Any]) -> dict[str, Any]:
    count = max(1, min(int(_num(args, "count", 1)), 50))
    version = str(args.get("version") or "4")
    if version == "1":
        ids = [str(uuid.uuid1()) for _ in range(count)]
    elif version == "4":
        ids = [str(uuid.uuid4()) for _ in range(count)]
    else:
        raise ValueError("version must be 1 or 4")
    return {"ids": ids, "count": count}


@cap("password_strength", "code", "Password check", "{password}", "how long a password would resist guessing")
def password_strength(args: dict[str, Any]) -> dict[str, Any]:
    password = _text(args, "password")
    classes = {"lower": bool(re.search(r"[a-z]", password)), "upper": bool(re.search(r"[A-Z]", password)),
               "digit": bool(re.search(r"\d", password)),
               "symbol": bool(re.search(r"[^A-Za-z0-9]", password))}
    pools = sum({"lower": 26, "upper": 26, "digit": 10, "symbol": 33}[name] * int(present)
                for name, present in classes.items())
    entropy = round(len(password) * math.log2(pools), 1) if pools else 0.0
    label = "weak" if entropy < 40 else "fair" if entropy < 60 else "strong" if entropy < 80 else "excellent"
    weak_bits = [w for w in ("password", "123456", "qwerty", "admin", "ella") if w in password.lower()]
    return {"entropy_bits": entropy, "label": label, "classes": classes,
            "weak_patterns": weak_bits, "length": len(password)}


@cap("password_make", "code", "Make password", "{length?, symbols?}", "a strong password from the system's own randomness")
def password_make(args: dict[str, Any]) -> dict[str, Any]:
    length = max(8, min(int(_num(args, "length", 20)), 128))
    symbols = bool(args.get("symbols", True))
    alphabet = string.ascii_letters + string.digits + (string.punctuation if symbols else "")
    while True:
        out = "".join(secrets.choice(alphabet) for _ in range(length))
        if (re.search(r"[a-z]", out) and re.search(r"[A-Z]", out) and re.search(r"\d", out)
                and (not symbols or re.search(r"[^A-Za-z0-9]", out))):
            return {"password": out, "length": length}


@cap("md_toc", "code", "Markdown TOC", "{text}", "build a table of contents from markdown headings")
def md_toc(args: dict[str, Any]) -> dict[str, Any]:
    text = _text(args)
    items = []
    for line in text.splitlines():
        m = re.match(r"^(#{1,6})\s+(.*)$", line)
        if not m:
            continue
        title = m.group(2).strip()
        anchor = re.sub(r"[^a-z0-9 -]", "", title.lower()).replace(" ", "-")
        items.append({"level": len(m.group(1)), "title": title, "anchor": anchor})
    if not items:
        raise ValueError("no markdown headings found")
    lines = [f"{'  ' * (i['level'] - 1)}- [{i['title']}](#{i['anchor']})" for i in items]
    return {"toc": "\n".join(lines), "headings": items}


# ── time, money, numbers ──────────────────────────────────────────────────
@cap("date_diff", "time", "Date gap", "{a, b, unit?}", "how far apart two dates are")
def date_diff(args: dict[str, Any]) -> dict[str, Any]:
    def parse(value: Any, key: str) -> date:
        try:
            return date.fromisoformat(str(value)[:10])
        except ValueError:
            raise ValueError(f"'{key}' must be a date like 2026-12-05")

    a, b = parse(args.get("a"), "a"), parse(args.get("b"), "b")
    days = (b - a).days
    unit = str(args.get("unit") or "days")
    scale = {"days": 1, "weeks": 7, "hours": 1 / 24, "months": 30.4375, "years": 365.25}
    if unit not in scale:
        raise ValueError("unit must be days, weeks, hours, months or years")
    return {"days": days, "absolute_days": abs(days), "unit": unit,
            "value": round(days / scale[unit], 2), "direction": "after" if days >= 0 else "before"}


@cap("business_days", "time", "Working days", "{a, b, holidays?}", "working days between two dates, weekends skipped")
def business_days(args: dict[str, Any]) -> dict[str, Any]:
    try:
        a = date.fromisoformat(str(args.get("a"))[:10])
        b = date.fromisoformat(str(args.get("b"))[:10])
        holidays = {date.fromisoformat(str(h)[:10]) for h in (args.get("holidays") or [])}
    except ValueError as exc:
        raise ValueError(f"dates must look like 2026-12-05 ({exc})")
    step = 1 if b >= a else -1
    cursor, count = a, 0
    while cursor != b:
        cursor += timedelta(days=step)
        if cursor.weekday() < 5 and cursor not in holidays:
            count += 1
    return {"business_days": count, "holidays_skipped": len(holidays)}


@cap("tz_convert", "time", "Time zone", "{value, to, from?}", "move a time into another city's clock")
def tz_convert(args: dict[str, Any]) -> dict[str, Any]:
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

    try:
        src = ZoneInfo(str(args.get("from") or "UTC"))
        dst = ZoneInfo(_text(args, "to"))
    except ZoneInfoNotFoundError as exc:
        raise ValueError(f"unknown time zone: {exc}")
    raw = args.get("value")
    if raw in (None, ""):
        moment = datetime.now(src)
    else:
        try:
            moment = datetime.fromisoformat(str(raw))
        except ValueError:
            raise ValueError("value must look like 2026-12-05T07:00")
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=src)
    moved = moment.astimezone(dst)
    return {"in": moved.isoformat(timespec="minutes"), "zone": str(dst),
            "offset": moved.strftime("%z"), "weekday": moved.strftime("%A")}


@cap("duration_human", "time", "Duration", "{seconds}", "put a number of seconds into words")
def duration_human(args: dict[str, Any]) -> dict[str, Any]:
    seconds = int(_num(args, "seconds"))
    sign = "-" if seconds < 0 else ""
    seconds = abs(seconds)
    days, rest = divmod(seconds, 86400)
    hours, rest = divmod(rest, 3600)
    minutes, secs = divmod(rest, 60)
    bits = [f"{n}{u}" for n, u in ((days, "d"), (hours, "h"), (minutes, "m"), (secs, "s")) if n]
    return {"human": sign + (" ".join(bits) if bits else "0s")}


@cap("unit_convert", "time", "Units", "{value, from, to}", "convert length, mass or temperature")
def unit_convert(args: dict[str, Any]) -> dict[str, Any]:
    value = _num(args, "value")
    src, dst = _text(args, "from").lower(), _text(args, "to").lower()
    temps = {"c": "c", "celsius": "c", "f": "f", "fahrenheit": "f", "k": "k", "kelvin": "k"}
    if src in temps and dst in temps:
        celsius = {"c": value, "f": (value - 32) * 5 / 9, "k": value - 273.15}[temps[src]]
        out = {"c": celsius, "f": celsius * 9 / 5 + 32, "k": celsius + 273.15}[temps[dst]]
        return {"value": round(out, 3), "from": src, "to": dst}
    table = {"mm": 0.001, "cm": 0.01, "m": 1.0, "km": 1000.0, "in": 0.0254, "ft": 0.3048,
             "yd": 0.9144, "mi": 1609.344, "g": 0.001, "kg": 1.0, "lb": 0.45359237, "oz": 0.0283495}
    if src not in table or dst not in table:
        raise ValueError("unknown unit; try mm,cm,m,km,in,ft,mi,g,kg,lb,oz or c,f,k")
    return {"value": round(value * table[src] / table[dst], 6), "from": src, "to": dst}


@cap("percent_change", "time", "Change %", "{before, after}", "the percentage move between two numbers")
def percent_change(args: dict[str, Any]) -> dict[str, Any]:
    before, after = _num(args, "before"), _num(args, "after")
    if before == 0:
        raise ValueError("before must not be zero")
    change = (after - before) / abs(before) * 100
    direction = "up" if change > 0 else "down" if change < 0 else "flat"
    return {"percent": round(change, 2), "direction": direction,
            "difference": round(after - before, 4)}


@cap("compound", "time", "Compound growth", "{principal, rate, periods?, years?}", "what a sum grows to at a given rate")
def compound(args: dict[str, Any]) -> dict[str, Any]:
    principal = _num(args, "principal")
    rate = _num(args, "rate")
    periods_per_year = max(1, int(_num(args, "periods", 1)))
    years = _num(args, "years", 10)
    rate = rate / 100 if rate > 1 else rate
    final = principal * (1 + rate / periods_per_year) ** (periods_per_year * years)
    return {"final": round(final, 2), "gain": round(final - principal, 2),
            "multiple": round(final / principal, 3) if principal else None}


@cap("emi", "time", "Loan EMI", "{principal, annual_rate, months}", "monthly payment and total interest")
def emi(args: dict[str, Any]) -> dict[str, Any]:
    principal = _num(args, "principal")
    annual = _num(args, "annual_rate")
    months = int(_num(args, "months"))
    if months <= 0:
        raise ValueError("months must be positive")
    r = annual / 12 / 100
    payment = (principal / months if r == 0
               else principal * r * (1 + r) ** months / ((1 + r) ** months - 1))
    return {"monthly": round(payment, 2), "total": round(payment * months, 2),
            "interest": round(payment * months - principal, 2)}


@cap("bill_split", "time", "Split a bill", "{total, people, tip_pct?}", "who owes what, tip included")
def bill_split(args: dict[str, Any]) -> dict[str, Any]:
    total = _num(args, "total")
    people = int(_num(args, "people", 1))
    tip = _num(args, "tip_pct", 0)
    if people <= 0:
        raise ValueError("people must be at least 1")
    grand = total * (1 + tip / 100)
    return {"per_person": round(grand / people, 2), "total": round(grand, 2),
            "tip": round(grand - total, 2), "people": people}


@cap("stats", "time", "Stats", "{values}", "mean, median and spread of a list of numbers")
def stats(args: dict[str, Any]) -> dict[str, Any]:
    values = _numbers(args, "values")
    return {"n": len(values), "mean": round(statistics.fmean(values), 4),
            "median": round(statistics.median(values), 4), "min": min(values), "max": max(values),
            "sum": round(sum(values), 4),
            "stdev": round(statistics.stdev(values), 4) if len(values) > 1 else 0.0}


@cap("percentile", "time", "Percentile", "{values, p?}", "the value below which p% of the data sits")
def percentile(args: dict[str, Any]) -> dict[str, Any]:
    values = sorted(_numbers(args, "values"))
    p = _num(args, "p", 50)
    if not 0 <= p <= 100:
        raise ValueError("p must be between 0 and 100")
    if len(values) == 1:
        return {"p": p, "value": values[0]}
    rank = (p / 100) * (len(values) - 1)
    low, high = math.floor(rank), math.ceil(rank)
    value = values[low] + (values[high] - values[low]) * (rank - low)
    return {"p": p, "value": round(value, 4), "rank": round(rank, 2)}


@cap("histogram", "time", "Histogram", "{values, bins?}", "bucket numbers so you can see their shape")
def histogram(args: dict[str, Any]) -> dict[str, Any]:
    values = _numbers(args, "values")
    bins = max(1, min(int(_num(args, "bins", 5)), 20))
    low, high = min(values), max(values)
    if low == high:
        return {"bins": [{"from": low, "to": high, "count": len(values)}], "peak_range": [low, high]}
    width = (high - low) / bins
    buckets = []
    for i in range(bins):
        start = low + i * width
        end = start + width
        count = sum(1 for v in values if (start <= v < end) or (i == bins - 1 and v == high))
        buckets.append({"from": round(start, 4), "to": round(end, 4), "count": count})
    peak = max(buckets, key=lambda b: b["count"])
    return {"bins": buckets, "peak_range": [peak["from"], peak["to"]]}


# ── files ─────────────────────────────────────────────────────────────────
@cap("csv_to_json", "files", "CSV to JSON", "{text, delimiter?}", "turn a CSV block into JSON rows")
def csv_to_json(args: dict[str, Any]) -> dict[str, Any]:
    text = _text(args)
    delimiter = str(args.get("delimiter") or ",")[:1]
    rows = list(csv.DictReader(io.StringIO(text), delimiter=delimiter))
    if not rows:
        raise ValueError("no data rows found (need a header line first)")
    return {"rows": rows, "count": len(rows), "columns": list(rows[0].keys())}


@cap("csv_stats", "files", "CSV numbers", "{text}", "per-column count, mean and range of a CSV")
def csv_stats(args: dict[str, Any]) -> dict[str, Any]:
    text = _text(args)
    rows = list(csv.DictReader(io.StringIO(text)))
    if not rows:
        raise ValueError("no data rows found")
    out: dict[str, Any] = {}
    for column in rows[0].keys():
        if not column:
            continue
        numbers = []
        for row in rows:
            raw = (row.get(column) or "").replace("%", "").replace(",", "").strip()
            try:
                numbers.append(float(raw))
            except ValueError:
                continue
        if numbers and len(numbers) == len(rows):
            out[column] = {"n": len(numbers), "mean": round(statistics.fmean(numbers), 3),
                           "min": min(numbers), "max": max(numbers)}
        else:
            out[column] = {"n": len(rows), "unique": len({(r.get(column) or "") for r in rows})}
    return {"columns": out, "rows": len(rows)}


@cap("disk_usage", "files", "Disk usage", "{path?}", "how much space a folder is really using")
def disk_usage(args: dict[str, Any]) -> dict[str, Any]:
    root = _safe_path(args.get("path"))
    total = files = 0
    by_type: dict[str, int] = {}
    for dirpath, _dirnames, filenames in os.walk(root):
        for name in filenames:
            try:
                size = (Path(dirpath) / name).stat().st_size
            except OSError:
                continue
            total += size
            files += 1
            ext = Path(name).suffix.lower() or "(none)"
            by_type[ext] = by_type.get(ext, 0) + size
    top = sorted(by_type.items(), key=lambda kv: -kv[1])[:6]
    return {"path": str(root.relative_to(ROOT)) if root != ROOT else ".",
            "bytes": total, "mb": round(total / 1048576, 2), "files": files,
            "by_type": [{"ext": e, "mb": round(s / 1048576, 2)} for e, s in top]}


SKIP_DIRS = {"node_modules", ".git", "__pycache__", ".venv", "dist", ".pytest_cache"}


@cap("large_files", "files", "Big files", "{path?, limit?}", "the files worth deleting first")
def large_files(args: dict[str, Any]) -> dict[str, Any]:
    root = _safe_path(args.get("path"))
    limit = max(1, min(int(_num(args, "limit", 10)), 100))
    found = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for name in filenames:
            path = Path(dirpath) / name
            try:
                found.append((path.stat().st_size, path))
            except OSError:
                continue
    found.sort(key=lambda item: -item[0])
    return {"files": [{"path": str(p.relative_to(ROOT)), "mb": round(s / 1048576, 2)}
                      for s, p in found[:limit]], "scanned": len(found)}


@cap("dup_files", "files", "Duplicates", "{path?, min_kb?}", "files that are byte-for-byte the same")
def dup_files(args: dict[str, Any]) -> dict[str, Any]:
    root = _safe_path(args.get("path"))
    min_bytes = int(_num(args, "min_kb", 4) * 1024)
    by_size: dict[int, list[Path]] = {}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for name in filenames:
            path = Path(dirpath) / name
            try:
                size = path.stat().st_size
            except OSError:
                continue
            if size >= min_bytes:
                by_size.setdefault(size, []).append(path)
    groups, wasted = [], 0
    for size, paths in by_size.items():
        if len(paths) < 2:
            continue
        by_hash: dict[str, list[Path]] = {}
        for path in paths:
            try:
                by_hash.setdefault(hashlib.sha256(path.read_bytes()).hexdigest(), []).append(path)
            except OSError:
                continue
        for digest_value, same in by_hash.items():
            if len(same) > 1:
                wasted += size * (len(same) - 1)
                groups.append({"size_kb": round(size / 1024, 1), "hash": digest_value[:12],
                               "files": [str(p.relative_to(ROOT)) for p in same]})
    return {"groups": groups, "wasted_mb": round(wasted / 1048576, 2), "count": len(groups)}


@cap("secret_scan", "files", "Secret scan", "{text}", "find credentials in text before it leaves the machine")
def secret_scan(args: dict[str, Any]) -> dict[str, Any]:
    text = _text(args)
    patterns = {
        "aws_key": r"AKIA[0-9A-Z]{16}",
        "github_token": r"\bgh[pousr]_[A-Za-z0-9]{20,}",
        "openai_key": r"\bsk-[A-Za-z0-9]{20,}",
        "google_key": r"\bAIza[0-9A-Za-z_-]{30,}",
        "private_key": r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
        "slack_token": r"\bxox[baprs]-[A-Za-z0-9-]{10,}",
        "jwt": r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.",
        "password_assign": r"(?i)(password|passwd|pwd)\s*[:=]\s*\S+",
        "url_with_password": r"://[^/\s:@]+:[^/\s@]+@",
    }
    hits = []
    for label, pattern in patterns.items():
        for match in re.finditer(pattern, text):
            sample = match.group(0)
            hits.append({"kind": label, "at": match.start(),
                         "preview": (sample[:2] + "…" + sample[-2:]) if len(sample) > 8 else "…"})
    return {"clean": not hits, "hits": hits[:100], "count": len(hits)}


# ── safety & operations ───────────────────────────────────────────────────
@cap("url_safety", "ops", "URL safety", "{url}", "say whether a link points somewhere dangerous or local")
def url_safety(args: dict[str, Any]) -> dict[str, Any]:
    import ipaddress
    from urllib.parse import urlparse

    url = _text(args, "url")
    parsed = urlparse(url if "://" in url else "http://" + url)
    host = (parsed.hostname or "").lower()
    if not host:
        raise ValueError("no host in that URL")
    risky = []
    if host in {"169.254.169.254", "metadata.google.internal", "metadata"}:
        risky.append("cloud metadata endpoint")
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_loopback:
            risky.append("this machine only")
        if ip.is_private:
            risky.append("private network address")
        if ip.is_link_local:
            risky.append("link-local address")
    except ValueError:
        if host == "localhost" or host.endswith(".local"):
            risky.append("local network name")
    if parsed.scheme == "http":
        risky.append("unencrypted (http)")
    verdict = ("block" if any("metadata" in r for r in risky)
               else "caution" if risky else "fine")
    return {"host": host, "scheme": parsed.scheme, "risky": risky,
            "safe": not risky, "verdict": verdict}


@cap("rate_limit_plan", "ops", "Rate limit plan", "{rps, burst?, retries?}", "how a client should pace itself against a limit")
def rate_limit_plan(args: dict[str, Any]) -> dict[str, Any]:
    rps = _num(args, "rps")
    if rps <= 0:
        raise ValueError("rps must be above zero")
    burst = max(1, int(_num(args, "burst", rps)))
    retries = max(0, min(int(_num(args, "retries", 5)), 20))
    backoff = [round(min(30.0, 0.5 * 2 ** i), 2) for i in range(retries)]
    return {"interval_seconds": round(1 / rps, 4), "burst": burst,
            "capacity_after_one_second_idle": min(burst, int(rps)),
            "backoff_seconds": backoff, "max_wait": sum(backoff)}


@cap("health_score", "ops", "Health score", "{cpu?, mem?, error_rate?, latency_ms?, queue?}", "one number from five live signals")
def health_score(args: dict[str, Any]) -> dict[str, Any]:
    cpu = min(100.0, max(0.0, _num(args, "cpu", 0)))
    mem = min(100.0, max(0.0, _num(args, "mem", 0)))
    errors = max(0.0, _num(args, "error_rate", 0))
    latency = max(0.0, _num(args, "latency_ms", 0))
    queue = max(0.0, _num(args, "queue", 0))
    score = 100.0
    score -= cpu * 0.22
    score -= mem * 0.18
    score -= min(100.0, errors * 4) * 0.30
    score -= min(100.0, latency / 12) * 0.20
    score -= min(100.0, queue) * 0.10
    score = round(max(0.0, min(100.0, score)), 1)
    verdict = ("healthy" if score >= 80 else "watch" if score >= 60
               else "degraded" if score >= 40 else "critical")
    worst = max((("cpu", cpu), ("memory", mem), ("errors", errors * 4),
                 ("latency", latency / 12), ("queue", queue)), key=lambda kv: kv[1])[0]
    return {"score": score, "verdict": verdict, "worst_signal": worst}


@cap("checksum_tree", "ops", "Checksums", "{path?}", "sha256 of every file, so you can prove nothing changed")
def checksum_tree(args: dict[str, Any]) -> dict[str, Any]:
    root = _safe_path(args.get("path"))
    entries = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for name in sorted(filenames):
            path = Path(dirpath) / name
            try:
                if path.stat().st_size > 8 * 1024 * 1024:
                    continue
                entries.append([str(path.relative_to(ROOT)),
                                hashlib.sha256(path.read_bytes()).hexdigest()])
            except OSError:
                continue
    entries.sort()
    manifest = json.dumps(entries, separators=(",", ":")).encode()
    return {"files": len(entries), "root_hash": hashlib.sha256(manifest).hexdigest()[:32],
            "entries": entries[:50]}


# ── planning ──────────────────────────────────────────────────────────────
@cap("pomodoro", "plan", "Pomodoro plan", "{total_minutes, focus?, break?}", "lay out a working session in blocks")
def pomodoro(args: dict[str, Any]) -> dict[str, Any]:
    total = int(_num(args, "total_minutes", 90))
    focus = max(5, int(_num(args, "focus", 25)))
    rest = max(1, int(_num(args, "break", 5)))
    if total < focus:
        raise ValueError("total_minutes must be at least one focus block")
    blocks, used = [], 0
    while used + focus <= total:
        tail = 0 if used + focus + rest > total else rest
        blocks.append({"work": focus, "then_break": tail})
        used += focus + tail
    focus_total = sum(b["work"] for b in blocks)
    return {"blocks": blocks, "focus_minutes": focus_total, "count": len(blocks),
            "leftover": total - used}


@cap("agenda", "plan", "Agenda", "{items, minutes}", "give every discussion point its slice of the meeting")
def agenda(args: dict[str, Any]) -> dict[str, Any]:
    raw = args.get("items")
    if isinstance(raw, str):
        items = [i.strip(" -•\t") for i in re.split(r"[\n;]+", raw) if i.strip()]
    elif isinstance(raw, list):
        items = [str(i).strip() for i in raw if str(i).strip()]
    else:
        raise ValueError("'items' must be a list or a multi-line string")
    if not items:
        raise ValueError("no agenda points given")
    minutes = int(_num(args, "minutes", 30))
    wrap = max(2, round(minutes * 0.1))
    per = max(1, (minutes - wrap) // len(items))
    lines = [f"{i + 1}. {title} — {per} min" for i, title in enumerate(items)]
    return {"agenda": lines, "per_item": per, "wrap_up": wrap, "total": per * len(items) + wrap}


@cap("checklist", "plan", "Checklist", "{text}", "read a checklist and say what is left")
def checklist(args: dict[str, Any]) -> dict[str, Any]:
    text = _text(args)
    open_items, done_items = [], []
    for line in text.splitlines():
        m = re.match(r"^\s*[-*]\s*\[( |x|X)\]\s*(.+)$", line)
        if m:
            (done_items if m.group(1).lower() == "x" else open_items).append(m.group(2).strip())
        elif line.strip():
            open_items.append(line.strip(" -*"))
    total = len(open_items) + len(done_items)
    if not total:
        raise ValueError("nothing to do in that text")
    return {"open": open_items, "done": done_items, "progress": round(len(done_items) / total, 2),
            "next": open_items[0] if open_items else None}


@cap("eisenhower", "plan", "Sort by urgency", "{tasks}", "put tasks into do, schedule, delegate or drop")
def eisenhower(args: dict[str, Any]) -> dict[str, Any]:
    tasks = args.get("tasks")
    if not isinstance(tasks, list) or not tasks:
        raise ValueError("'tasks' must be a list of {title, urgent, important}")
    buckets: dict[str, list[str]] = {"do now": [], "schedule": [], "delegate": [], "drop": []}
    for task in tasks:
        if isinstance(task, str):
            task = {"title": task, "urgent": True, "important": True}
        if not isinstance(task, dict):
            raise ValueError("every task must be an object or a string")
        title = str(task.get("title") or "").strip()
        if not title:
            raise ValueError("every task needs a title")
        urgent, important = bool(task.get("urgent")), bool(task.get("important"))
        key = ("do now" if urgent and important else "schedule" if important
               else "delegate" if urgent else "drop")
        buckets[key].append(title)
    return {"buckets": buckets, "counts": {k: len(v) for k, v in buckets.items()}}


@cap("pert", "plan", "Estimate", "{optimistic, likely, pessimistic}", "three-point estimate with its uncertainty")
def pert(args: dict[str, Any]) -> dict[str, Any]:
    o, m, p = _num(args, "optimistic"), _num(args, "likely"), _num(args, "pessimistic")
    if not o <= m <= p:
        raise ValueError("need optimistic ≤ likely ≤ pessimistic")
    expected = (o + 4 * m + p) / 6
    sd = (p - o) / 6
    return {"expected": round(expected, 2), "stdev": round(sd, 2),
            "range_95": [round(max(0.0, expected - 1.96 * sd), 2),
                         round(expected + 1.96 * sd, 2)]}


# ── registry plumbing ─────────────────────────────────────────────────────
def catalog() -> list[dict[str, Any]]:
    return [{"name": c["name"], "group": c["group"], "title": c["title"],
             "args": c["args"], "say": c["say"]} for c in CAPS.values()]


def by_group() -> dict[str, list[dict[str, Any]]]:
    out: dict[str, list[dict[str, Any]]] = {}
    for entry in catalog():
        out.setdefault(entry["group"], []).append(entry)
    return out


def run(name: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
    """Run one capability. Unknown names raise KeyError, bad input ValueError."""
    entry = CAPS[name]
    started = time.perf_counter()
    result = entry["fn"](dict(args or {}))
    return {"ok": True, "cap": name, "title": entry["title"], "result": result,
            "ms": round((time.perf_counter() - started) * 1000, 2)}
