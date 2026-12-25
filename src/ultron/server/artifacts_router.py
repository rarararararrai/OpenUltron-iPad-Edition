"""Export assistant-authored content as downloadable documents."""

from __future__ import annotations

import io
import re
from typing import Literal
from urllib.parse import quote

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

router = APIRouter(prefix="/v1/artifacts", tags=["artifacts"])


class ExportRequest(BaseModel):
    content: str = Field(min_length=1, max_length=500_000)
    format: Literal["txt", "md", "docx", "pptx"]
    filename: str = Field(default="ultron-document", max_length=100)


def _safe_filename(value: str) -> str:
    value = re.sub(r"[^\\wぁ-んァ-ヶ一-龠.-]+", "-", value, flags=re.UNICODE).strip(".-")
    return (value or "ultron-document")[:80]


def _paragraph_lines(content: str):
    for line in content.splitlines():
        stripped = line.strip()
        if not stripped:
            yield ("blank", "")
        elif stripped.startswith("### "):
            yield ("h3", stripped[4:])
        elif stripped.startswith("## "):
            yield ("h2", stripped[3:])
        elif stripped.startswith("# "):
            yield ("h1", stripped[2:])
        elif stripped.startswith(("- ", "* ")):
            yield ("bullet", stripped[2:])
        elif re.match(r"^\\d+[.)]\\s+", stripped):
            yield ("number", re.sub(r"^\\d+[.)]\\s+", "", stripped))
        else:
            yield ("paragraph", stripped)


def _make_docx(content: str) -> bytes:
    try:
        from docx import Document
        from docx.shared import Pt
    except ImportError as exc:
        raise HTTPException(status_code=503, detail="DOCX export is unavailable") from exc
    doc = Document()
    normal = doc.styles["Normal"]
    normal.font.name = "Yu Gothic"
    normal.font.size = Pt(10.5)
    for kind, text in _paragraph_lines(content):
        if kind == "blank":
            continue
        if kind.startswith("h") and kind[1:].isdigit():
            doc.add_heading(text, level=int(kind[1]))
        elif kind == "bullet":
            doc.add_paragraph(text, style="List Bullet")
        elif kind == "number":
            doc.add_paragraph(text, style="List Number")
        else:
            doc.add_paragraph(text)
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


def _make_pptx(content: str) -> bytes:
    try:
        from pptx import Presentation
        from pptx.util import Inches, Pt
    except ImportError as exc:
        raise HTTPException(status_code=503, detail="PowerPoint export is unavailable") from exc
    prs = Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)
    chunks: list[tuple[str, list[str]]] = []
    title = "ULTRON 資料"
    bullets: list[str] = []
    for kind, text in _paragraph_lines(content):
        if kind == "h1":
            if bullets:
                chunks.append((title, bullets))
            title, bullets = text, []
        elif kind == "h2":
            if bullets:
                chunks.append((title, bullets))
            title, bullets = text, []
        elif kind != "blank":
            bullets.append(("• " if kind in {"bullet", "number"} else "") + text)
    if bullets or not chunks:
        chunks.append((title, bullets))
    for slide_title, lines in chunks:
        slide = prs.slides.add_slide(prs.slide_layouts[1])
        slide.shapes.title.text = slide_title[:180]
        frame = slide.placeholders[1].text_frame
        frame.clear()
        for index, line in enumerate(lines[:12]):
            paragraph = frame.paragraphs[0] if index == 0 else frame.add_paragraph()
            paragraph.text = line[:500]
            paragraph.font.name = "Yu Gothic"
            paragraph.font.size = Pt(20)
    out = io.BytesIO()
    prs.save(out)
    return out.getvalue()


@router.post("/export")
async def export_document(body: ExportRequest):
    """Create a downloadable TXT, Markdown, Word, or PowerPoint document."""
    name = _safe_filename(body.filename)
    if body.format in {"txt", "md"}:
        data = body.content.encode("utf-8")
        media_type = "text/plain; charset=utf-8" if body.format == "txt" else "text/markdown; charset=utf-8"
    elif body.format == "docx":
        data = _make_docx(body.content)
        media_type = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    else:
        data = _make_pptx(body.content)
        media_type = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
    filename = name + "." + body.format
    headers = {"Content-Disposition": "attachment; filename*=UTF-8''" + quote(filename)}
    return StreamingResponse(io.BytesIO(data), media_type=media_type, headers=headers)
