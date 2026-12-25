"""Export assistant-authored content as downloadable documents."""

from __future__ import annotations

import io
import re
import textwrap
from typing import Literal
from urllib.parse import quote
from xml.sax.saxutils import escape

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

router = APIRouter(prefix="/v1/artifacts", tags=["artifacts"])


class ExportRequest(BaseModel):
    content: str = Field(min_length=1, max_length=500_000)
    format: Literal["txt", "md", "docx", "pptx", "pdf"]
    filename: str = Field(default="ultron-document", max_length=100)


def _safe_filename(value: str) -> str:
    value = re.sub(r"[^\wぁ-んァ-ヶ一-龠.-]+", "-", value, flags=re.UNICODE).strip(".-")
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
        elif re.match(r"^\d+[.)]\s+", stripped):
            yield ("number", re.sub(r"^\d+[.)]\s+", "", stripped))
        else:
            yield ("paragraph", stripped)


def _make_docx(content: str) -> bytes:
    """Create a Word document from basic Markdown structure."""
    try:
        from docx import Document
        from docx.shared import Pt
    except ImportError as exc:
        raise HTTPException(
            status_code=503, detail="DOCX export is unavailable"
        ) from exc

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
    output = io.BytesIO()
    doc.save(output)
    return output.getvalue()


def _make_pdf(content: str) -> bytes:
    """Render a Japanese-capable PDF using ReportLab's built-in CID font."""
    try:
        from reportlab.lib import colors
        from reportlab.lib.enums import TA_LEFT
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.cidfonts import UnicodeCIDFont
        from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer
    except ImportError as exc:
        raise HTTPException(
            status_code=503, detail="PDF export is unavailable"
        ) from exc

    font_name = "HeiseiMin-W3"
    if font_name not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(UnicodeCIDFont(font_name))
    styles = getSampleStyleSheet()
    body = ParagraphStyle(
        "UltronBody",
        parent=styles["BodyText"],
        fontName=font_name,
        fontSize=10,
        leading=16,
        alignment=TA_LEFT,
        textColor=colors.HexColor("#222222"),
        spaceAfter=7,
    )
    heading_styles = {
        1: ParagraphStyle(
            "UltronH1",
            parent=body,
            fontSize=20,
            leading=27,
            spaceBefore=14,
            spaceAfter=12,
        ),
        2: ParagraphStyle(
            "UltronH2",
            parent=body,
            fontSize=15,
            leading=21,
            spaceBefore=12,
            spaceAfter=8,
        ),
        3: ParagraphStyle(
            "UltronH3",
            parent=body,
            fontSize=12,
            leading=18,
            spaceBefore=9,
            spaceAfter=6,
        ),
    }
    story = []
    for kind, text in _paragraph_lines(content):
        if kind == "blank":
            story.append(Spacer(1, 5))
            continue
        safe_text = escape(text)
        if kind.startswith("h") and kind[1:].isdigit():
            story.append(Paragraph(safe_text, heading_styles[int(kind[1])]))
        elif kind in {"bullet", "number"}:
            story.append(Paragraph("・ " + safe_text, body))
        else:
            story.append(Paragraph(safe_text, body))

    output = io.BytesIO()
    SimpleDocTemplate(
        output,
        pagesize=A4,
        rightMargin=48,
        leftMargin=48,
        topMargin=48,
        bottomMargin=48,
        title="ULTRON Document",
    ).build(story)
    return output.getvalue()


def _make_pptx(content: str) -> bytes:
    """Create a PowerPoint presentation with headings as slide breaks."""
    try:
        from pptx import Presentation
        from pptx.util import Inches, Pt
    except ImportError as exc:
        raise HTTPException(
            status_code=503, detail="PowerPoint export is unavailable"
        ) from exc

    presentation = Presentation()
    presentation.slide_width = Inches(13.333)
    presentation.slide_height = Inches(7.5)
    slides: list[tuple[str, list[str]]] = []
    title = "ULTRON 資料"
    lines: list[str] = []
    for kind, text in _paragraph_lines(content):
        if kind in {"h1", "h2"}:
            if lines:
                slides.append((title, lines))
            title, lines = text, []
        elif kind != "blank":
            prefix = "• " if kind in {"bullet", "number"} else ""
            lines.extend(
                textwrap.wrap(
                    prefix + text,
                    width=70,
                    break_long_words=True,
                    break_on_hyphens=False,
                )
                or [""]
            )
    if lines or not slides:
        slides.append((title, lines))

    for slide_title, slide_lines in slides:
        pages = []
        for start in range(0, len(slide_lines), 10):
            pages.append(slide_lines[start : start + 10])
        if not pages:
            pages.append([])
        for page_index, page_lines in enumerate(pages):
            slide = presentation.slides.add_slide(presentation.slide_layouts[1])
            suffix = "（続き）" if page_index else ""
            slide.shapes.title.text = slide_title + suffix
            frame = slide.placeholders[1].text_frame
            frame.clear()
            for index, line in enumerate(page_lines):
                paragraph = frame.paragraphs[0] if index == 0 else frame.add_paragraph()
                paragraph.text = line
                paragraph.font.name = "Yu Gothic"
                paragraph.font.size = Pt(20)

    output = io.BytesIO()
    presentation.save(output)
    return output.getvalue()


@router.post("/export")
async def export_document(body: ExportRequest):
    """Create a downloadable TXT, Markdown, Word, PowerPoint, or PDF file."""
    name = _safe_filename(body.filename)
    if body.format in {"txt", "md"}:
        data = body.content.encode("utf-8")
        media_type = (
            "text/plain; charset=utf-8"
            if body.format == "txt"
            else "text/markdown; charset=utf-8"
        )
    elif body.format == "docx":
        data = _make_docx(body.content)
        media_type = (
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        )
    elif body.format == "pptx":
        data = _make_pptx(body.content)
        media_type = (
            "application/vnd.openxmlformats-officedocument.presentationml.presentation"
        )
    else:
        data = _make_pdf(body.content)
        media_type = "application/pdf"

    filename = name + "." + body.format
    headers = {"Content-Disposition": "attachment; filename*=UTF-8''" + quote(filename)}
    return StreamingResponse(io.BytesIO(data), media_type=media_type, headers=headers)
