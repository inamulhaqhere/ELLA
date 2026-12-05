"""Strict HUD block schema. The server validates every block it emits; the
TypeScript client mirrors these with zod so a malformed block never renders.
"""
from __future__ import annotations

from typing import Annotated, Any, Literal, Union

from pydantic import BaseModel, ConfigDict, Field, HttpUrl


class _Block(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    span: int = Field(default=1, ge=1, le=4, description="bento columns this block occupies")


class MarkdownNote(_Block):
    type: Literal["markdown_note"] = "markdown_note"
    title: str = Field(min_length=1, max_length=160)
    body: list[str] = Field(default_factory=list, max_length=24)
    tone: Literal["neutral", "crimson", "cyan"] = "neutral"


class MetricKpi(_Block):
    type: Literal["metric_kpi"] = "metric_kpi"
    label: str
    value: str
    unit: str = ""
    context: str = ""


class BarDatum(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: str
    value: float


class BarChart(_Block):
    type: Literal["bar_chart"] = "bar_chart"
    title: str
    bars: list[BarDatum] = Field(min_length=1, max_length=12)
    x_label: str = ""
    y_label: str = ""
    footnote: str = ""


class CodePayload(_Block):
    type: Literal["code_payload"] = "code_payload"
    title: str
    language: str = "bash"
    code: str
    caption: str = ""


class MediaEmbed(_Block):
    type: Literal["media_embed"] = "media_embed"
    title: str
    url: str
    kind: Literal["image", "video", "frame", "link"] = "image"
    credit: str = ""
    alt: str = ""


class SourceRef(BaseModel):
    model_config = ConfigDict(extra="forbid")
    n: int
    title: str
    url: str
    domain: str = ""


class NotesRail(_Block):
    type: Literal["notes_rail"] = "notes_rail"
    title: str = "NOTES"
    notes: list[str] = Field(default_factory=list, max_length=60)
    sources: list[SourceRef] = Field(default_factory=list, max_length=40)


Block = Annotated[
    Union[MarkdownNote, MetricKpi, BarChart, CodePayload, MediaEmbed, NotesRail],
    Field(discriminator="type"),
]


class BlocksPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    report_id: str
    title: str
    blocks: list[Block] = Field(min_length=0, max_length=24)
    spoken: str = ""


class ResearchJobInfo(BaseModel):
    model_config = ConfigDict(extra="forbid")
    job_id: str
    topic: str
    status: Literal["queued", "searching", "reading", "synthesizing", "done", "failed", "cancelled"]
    version: int = 1
    started_at: float
    elapsed_ms: int = 0
    blocks: int = 0
    sources: int = 0
    progress: float = Field(default=0.0, ge=0.0, le=1.0)
    detail: str = ""


class ToolRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    method: Literal["GET", "POST", "PUT", "DELETE", "PATCH", "HEAD"] = "GET"
    url: str = Field(pattern=r"^https?://")
    headers: dict[str, str] = Field(default_factory=dict)
    json_body: Any | None = None
    body: str | None = None
    timeout_s: float = Field(default=15.0, ge=1, le=60)
    confirmed: bool = False
    reason: str = ""


class ToolResult(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ok: bool
    status: int | None = None
    ms: int = 0
    headers: dict[str, str] = Field(default_factory=dict)
    body_preview: str = ""
    spoken: str = ""
    error: str = ""


class Report(BaseModel):
    id: str
    session_id: str
    topic: str
    status: str
    created_at: float
    updated_at: float
    spoken: str = ""
    summary: str = ""
    sources: list[SourceRef] = Field(default_factory=list)
    blocks: list[dict[str, Any]] = Field(default_factory=list)
    kind: str = "research"
