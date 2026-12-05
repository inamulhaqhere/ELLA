"""ELLA · docs — read the file the user actually has.

Knowledge ingest in the app was paste-or-link only, which is the one format a
real desk rarely produces. This reads the common ones with the standard library
alone (docx, xlsx and pptx are zip + XML) and falls back to pypdf for PDF when it
is installed. No network, no upload, nothing leaves the machine.
"""

from __future__ import annotations

import csv
import html
import io
import json
import re
import zipfile
from pathlib import Path
from typing import Any

TEXTUAL = {".txt", ".md", ".markdown", ".log", ".rst", ".json", ".yaml", ".yml",
           ".py", ".js", ".ts", ".tsx", ".jsx", ".html", ".htm", ".css", ".sql",
           ".sh", ".bat", ".ini", ".toml", ".xml"}

MAX_BYTES = 12 * 1024 * 1024


def _strip_tags(xml: str) -> str:
    xml = re.sub(r"<w:p[ >]", "\n<w:p ", xml)
    xml = re.sub(r"<a:p>", "\n<a:p>", xml)
    xml = re.sub(r"<br\s*/?>", "\n", xml)
    text = re.sub(r"<[^>]+>", "", xml)
    return html.unescape(text)


def _docx(z: zipfile.ZipFile) -> str:
    return _strip_tags(z.read("word/document.xml").decode("utf-8", "replace"))


def _pptx(z: zipfile.ZipFile) -> str:
    slides = sorted(n for n in z.namelist() if re.match(r"ppt/slides/slide\d+\.xml$", n))
    out = []
    for i, name in enumerate(slides, 1):
        out.append(f"## Slide {i}\n" + _strip_tags(z.read(name).decode("utf-8", "replace")))
    return "\n\n".join(out)


def _xlsx(z: zipfile.ZipFile) -> str:
    shared: list[str] = []
    if "xl/sharedStrings.xml" in z.namelist():
        raw = z.read("xl/sharedStrings.xml").decode("utf-8", "replace")
        for si in re.findall(r"<si>(.*?)</si>", raw, re.S):
            shared.append("".join(re.findall(r"<t[^>]*>(.*?)</t>", si, re.S)))
    out = []
    for name in sorted(n for n in z.namelist() if re.match(r"xl/worksheets/sheet\d+\.xml$", n)):
        raw = z.read(name).decode("utf-8", "replace")
        out.append(f"## {Path(name).stem}")
        for row in re.findall(r"<row[^>]*>(.*?)</row>", raw, re.S):
            cells = []
            for c in re.findall(r"<c[^>]*?(?:/>|>.*?</c>)", row, re.S):
                t = re.search(r't="(\w+)"', c)
                v = re.search(r"<v>(.*?)</v>", c, re.S)
                inline = re.search(r"<is>.*?<t[^>]*>(.*?)</t>", c, re.S)
                if inline:
                    cells.append(html.unescape(inline.group(1)))
                elif v and t and t.group(1) == "s":
                    try:
                        cells.append(shared[int(v.group(1))])
                    except (ValueError, IndexError):
                        cells.append(v.group(1))
                elif v:
                    cells.append(v.group(1))
                else:
                    cells.append("")
            line = " | ".join(cells).strip(" |")
            if line:
                out.append(line)
    return "\n".join(out)


def _pdf(data: bytes) -> str:
    try:
        from pypdf import PdfReader  # optional, not in requirements on purpose
    except Exception as e:
        raise RuntimeError("PDF needs pypdf: pip install pypdf") from e
    reader = PdfReader(io.BytesIO(data))
    return "\n\n".join((p.extract_text() or "") for p in reader.pages)


def _csv(data: bytes) -> str:
    text = data.decode("utf-8", "replace")
    rows = list(csv.reader(io.StringIO(text)))
    return "\n".join(" | ".join(r) for r in rows[:5000])


def _html(data: bytes) -> str:
    raw = data.decode("utf-8", "replace")
    raw = re.sub(r"(?is)<(script|style).*?</\1>", " ", raw)
    raw = re.sub(r"(?i)</(p|div|li|h[1-6]|tr)>", "\n", raw)
    return html.unescape(re.sub(r"<[^>]+>", " ", raw))


def extract_path(path: str | Path) -> dict[str, Any]:
    """Return {title, kind, text, bytes} for one file, or raise a readable error."""
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(str(p))
    size = p.stat().st_size
    if size > MAX_BYTES:
        raise ValueError(f"file is {size // 1024 // 1024} MB, cap is {MAX_BYTES // 1024 // 1024} MB")
    suf = p.suffix.lower()
    if suf in TEXTUAL:
        text, kind = p.read_text("utf-8", "replace"), suf.lstrip(".")
    elif suf == ".csv":
        text, kind = _csv(p.read_bytes()), "csv"
    elif suf in (".docx", ".xlsx", ".pptx"):
        with zipfile.ZipFile(p) as z:
            text = {".docx": _docx, ".xlsx": _xlsx, ".pptx": _pptx}[suf](z)
        kind = suf.lstrip(".")
    elif suf == ".pdf":
        text, kind = _pdf(p.read_bytes()), "pdf"
    else:
        raise ValueError(f"{suf or 'no extension'} is not a document I can read yet")
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return {"title": p.name, "kind": kind, "text": text, "bytes": size}


def extract_bytes(name: str, data: bytes) -> dict[str, Any]:
    """Same as extract_path for an upload that never touches the disk."""
    suf = Path(name).suffix.lower()
    if len(data) > MAX_BYTES:
        raise ValueError("upload too large")
    buf = io.BytesIO(data)
    if suf == ".pdf":
        text, kind = _pdf(data), "pdf"
    elif suf in (".docx", ".xlsx", ".pptx"):
        with zipfile.ZipFile(buf) as z:
            text = {".docx": _docx, ".xlsx": _xlsx, ".pptx": _pptx}[suf](z)
        kind = suf.lstrip(".")
    elif suf == ".csv":
        text, kind = _csv(data), "csv"
    elif suf in (".html", ".htm"):
        text, kind = _html(data), "html"
    elif suf in TEXTUAL:
        text, kind = data.decode("utf-8", "replace"), suf.lstrip(".")
    else:
        raise ValueError(f"{suf or 'no extension'} is not a document I can read yet")
    return {"title": name, "kind": kind, "text": re.sub(r"\n{3,}", "\n\n", text).strip(), "bytes": len(data)}


def outline(text: str, limit: int = 12) -> list[str]:
    """Headings if the document has them, else the first line of each paragraph."""
    heads = [m.strip() for m in re.findall(r"(?m)^#{1,6}\s+(.+)$", text)][:limit]
    if heads:
        return heads
    paras = [p.strip() for p in re.split(r"\n{2,}", text) if p.strip()]
    return [p[:90] for p in paras[:limit]]


def to_json(doc: dict[str, Any]) -> str:
    return json.dumps({k: doc[k] for k in ("title", "kind", "bytes")}, ensure_ascii=False)
