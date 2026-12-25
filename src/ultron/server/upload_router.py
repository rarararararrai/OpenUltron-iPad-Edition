"""Upload / Paste router for ingesting documents into the knowledge store."""

from __future__ import annotations

import io
import logging
import uuid
from typing import List, Optional

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from pydantic import BaseModel

from ultron.connectors.store import KnowledgeStore
from ultron.core.config import DEFAULT_CONFIG_DIR

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/v1/connectors/upload", tags=["upload"])

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_ALLOWED_EXTENSIONS = {".txt", ".md", ".csv", ".pdf", ".docx", ".pptx", ".xlsx"}
_MAX_UPLOAD_BYTES = 10 * 1024 * 1024


def _chunk_text(text: str, max_chars: int = 1000) -> List[str]:
    """Split *text* into ~max_chars pieces at paragraph boundaries."""
    paragraphs = text.split("\n\n")
    chunks: List[str] = []
    current = ""
    for para in paragraphs:
        para = para.strip()
        if not para:
            continue
        if current and len(current) + len(para) + 2 > max_chars:
            chunks.append(current.strip())
            current = para
        else:
            current = f"{current}\n\n{para}" if current else para
    if current.strip():
        chunks.append(current.strip())
    # Guard against very large paragraphs that exceed max_chars
    final: List[str] = []
    for chunk in chunks:
        while len(chunk) > max_chars:
            # Find last space within limit
            split_at = chunk.rfind(" ", 0, max_chars)
            if split_at == -1:
                split_at = max_chars
            final.append(chunk[:split_at].strip())
            chunk = chunk[split_at:].strip()
        if chunk:
            final.append(chunk)
    return final


def _extract_text_from_pdf(data: bytes) -> str:
    """Extract text from a PDF using pdfplumber or PyPDF2."""
    # Try pdfplumber first
    try:
        import pdfplumber  # type: ignore[import-untyped]

        with pdfplumber.open(io.BytesIO(data)) as pdf:
            pages = [p.extract_text() or "" for p in pdf.pages]
        return "\n\n".join(pages)
    except ImportError:
        pass

    # Fall back to PyPDF2
    try:
        from PyPDF2 import PdfReader  # type: ignore[import-untyped]

        reader = PdfReader(io.BytesIO(data))
        pages = [p.extract_text() or "" for p in reader.pages]
        return "\n\n".join(pages)
    except ImportError:
        raise HTTPException(
            status_code=500,
            detail=(
                "PDF parsing requires pdfplumber or PyPDF2. "
                "Install one with: pip install pdfplumber"
            ),
        )


def _extract_text_from_docx(data: bytes) -> str:
    """Extract text from a .docx file using python-docx."""
    try:
        from docx import Document  # type: ignore[import-untyped]

        doc = Document(io.BytesIO(data))
        parts = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
        for table_index, table in enumerate(doc.tables, start=1):
            rows = [
                " | ".join(cell.text.strip() for cell in row.cells)
                for row in table.rows
            ]
            rows = [row for row in rows if row.replace("|", "").strip()]
            if rows:
                parts.append(f"Table {table_index}\n" + "\n".join(rows))
        return "\n\n".join(parts)
    except ImportError:
        raise HTTPException(
            status_code=500,
            detail=(
                "DOCX parsing requires python-docx. "
                "Install with: pip install python-docx"
            ),
        )


def _extract_text_from_pptx(data: bytes) -> str:
    """Extract slide text from a PowerPoint presentation."""
    try:
        from pptx import Presentation  # type: ignore[import-untyped]
    except ImportError:
        raise HTTPException(
            status_code=500,
            detail="PowerPoint parsing is not installed on this server.",
        )
    presentation = Presentation(io.BytesIO(data))
    slides = []
    for index, slide in enumerate(presentation.slides, start=1):
        parts = []
        for shape in slide.shapes:
            if getattr(shape, "has_text_frame", False) and shape.text.strip():
                parts.append(shape.text.strip())
            if getattr(shape, "has_table", False):
                rows = [
                    " | ".join(cell.text.strip() for cell in row.cells)
                    for row in shape.table.rows
                ]
                rows = [row for row in rows if row.replace("|", "").strip()]
                if rows:
                    parts.append("\n".join(rows))
        if parts:
            slides.append(f"Slide {index}\n" + "\n".join(parts))
    return "\n\n".join(slides)


def _extract_text_from_xlsx(data: bytes) -> str:
    """Extract visible cell values from every worksheet in an XLSX workbook."""
    try:
        from openpyxl import load_workbook
    except ImportError as exc:
        raise HTTPException(
            status_code=500,
            detail="XLSX parsing requires openpyxl.",
        ) from exc

    workbook = load_workbook(
        io.BytesIO(data),
        read_only=True,
        data_only=True,
    )
    try:
        sheets = []
        for worksheet in workbook.worksheets:
            rows = []
            for row in worksheet.iter_rows(values_only=True):
                values = [
                    str(value).strip()
                    for value in row
                    if value is not None and str(value).strip()
                ]
                if values:
                    rows.append(" | ".join(values))
            if rows:
                sheets.append(f"Sheet: {worksheet.title}\n" + "\n".join(rows))
        return "\n\n".join(sheets)
    finally:
        workbook.close()


def _get_store() -> KnowledgeStore:
    """Return a KnowledgeStore pointing at the default knowledge DB."""
    db_path = DEFAULT_CONFIG_DIR / "knowledge.db"
    return KnowledgeStore(db_path=db_path)


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------


class PasteRequest(BaseModel):
    title: str = ""
    content: str


class IngestResponse(BaseModel):
    chunks_added: int
    source: str = "upload"
    extracted_text: str = ""


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


@router.post("/ingest", response_model=IngestResponse)
async def ingest_paste(body: PasteRequest) -> IngestResponse:
    """Ingest pasted text into the knowledge store."""
    text = body.content.strip()
    if not text:
        raise HTTPException(status_code=400, detail="Content is empty")

    store = _get_store()
    doc_id = str(uuid.uuid4())
    chunks = _chunk_text(text)

    for idx, chunk in enumerate(chunks):
        store.store(
            chunk,
            source="upload",
            doc_type="paste",
            doc_id=doc_id,
            title=body.title or "Pasted text",
            chunk_index=idx,
        )

    logger.info("Ingested %d chunks from pasted text (doc_id=%s)", len(chunks), doc_id)
    return IngestResponse(chunks_added=len(chunks))


@router.post("/ingest/files", response_model=IngestResponse)
async def ingest_files(
    files: List[UploadFile] = File(...),
    title: Optional[str] = Form(None),
    index: bool = Form(True),
) -> IngestResponse:
    """Extract uploaded files and optionally index them in the knowledge store.

    Chat attachments pass index=false: their extracted text is sent directly to
    the active conversation, avoiding a slower and unnecessary persistent
    knowledge-base write. The Data Sources page keeps the default index=true.
    """
    store = _get_store() if index else None
    total_chunks = 0
    extracted_parts: List[str] = []
    extracted_characters = 0
    max_return_chars = 40_000

    for upload in files:
        filename = upload.filename or "untitled"
        ext = ""
        if "." in filename:
            ext = "." + filename.rsplit(".", 1)[-1].lower()

        if ext not in _ALLOWED_EXTENSIONS:
            allowed = ", ".join(sorted(_ALLOWED_EXTENSIONS))
            raise HTTPException(
                status_code=400,
                detail=(f"Unsupported file type: {ext}. Allowed: {allowed}"),
            )

        data = await upload.read()
        if len(data) > _MAX_UPLOAD_BYTES:
            raise HTTPException(
                status_code=413,
                detail=f"File too large: {filename}. Maximum size is 10 MB per file.",
            )

        # Parse content based on extension
        if ext in (".txt", ".md", ".csv"):
            try:
                text = data.decode("utf-8")
            except UnicodeDecodeError:
                text = data.decode("latin-1")
        elif ext == ".pdf":
            text = _extract_text_from_pdf(data)
        elif ext == ".docx":
            text = _extract_text_from_docx(data)
        elif ext == ".pptx":
            text = _extract_text_from_pptx(data)
        elif ext == ".xlsx":
            text = _extract_text_from_xlsx(data)
        else:
            continue

        text = text.strip()
        if not text:
            raise HTTPException(
                status_code=422,
                detail=(
                    f"No extractable text found in {filename}. "
                    "Scanned PDFs and image-only slides need OCR."
                ),
            )

        remaining = max_return_chars - extracted_characters
        if remaining > 0:
            excerpt = text[:remaining]
            extracted_parts.append("### " + filename + "\n" + excerpt)
            extracted_characters += len(excerpt)
        indexed_chunks = 0
        if store is not None:
            doc_id = str(uuid.uuid4())
            doc_title = title or filename
            chunks = _chunk_text(text)
            for idx, chunk in enumerate(chunks):
                store.store(
                    chunk,
                    source="upload",
                    doc_type=ext.lstrip("."),
                    doc_id=doc_id,
                    title=doc_title,
                    chunk_index=idx,
                )
            indexed_chunks = len(chunks)
            total_chunks += indexed_chunks
        logger.info(
            "Extracted %d characters from %s; indexed %d chunks",
            len(text),
            filename,
            indexed_chunks,
        )

    extracted_text = "\n\n".join(extracted_parts)
    if extracted_characters >= max_return_chars:
        extracted_text += (
            "\n\n[添付資料の本文は40,000文字で切り詰められています。"
            "必要に応じて資料を分割して添付してください。]"
        )
    return IngestResponse(chunks_added=total_chunks, extracted_text=extracted_text)
