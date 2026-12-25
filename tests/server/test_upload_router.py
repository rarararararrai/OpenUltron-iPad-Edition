"""Tests for document upload extraction and optional knowledge indexing."""

from io import BytesIO

import pytest
from starlette.datastructures import UploadFile

from ultron.server import upload_router
from ultron.server.upload_router import (
    _extract_text_from_docx,
    _extract_text_from_pptx,
    _extract_text_from_xlsx,
)


@pytest.mark.asyncio
async def test_chat_attachment_extracts_without_persistent_indexing(monkeypatch):
    def unexpected_store():
        pytest.fail("chat-only attachments must not initialize the knowledge store")

    monkeypatch.setattr(upload_router, "_get_store", unexpected_store)
    upload = UploadFile(
        filename="notes.txt",
        file=BytesIO("資料の本文".encode("utf-8")),
    )

    result = await upload_router.ingest_files(files=[upload], index=False)

    assert result.chunks_added == 0
    assert "### notes.txt" in result.extracted_text
    assert "資料の本文" in result.extracted_text


@pytest.mark.asyncio
async def test_data_source_upload_still_indexes_by_default(monkeypatch):
    class FakeStore:
        def __init__(self):
            self.rows = []

        def store(self, *args, **kwargs):
            self.rows.append((args, kwargs))

    store = FakeStore()
    monkeypatch.setattr(upload_router, "_get_store", lambda: store)
    upload = UploadFile(filename="notes.txt", file=BytesIO(b"one paragraph"))

    result = await upload_router.ingest_files(files=[upload])

    assert result.chunks_added == 1
    assert len(store.rows) == 1
    assert "one paragraph" in result.extracted_text



def test_xlsx_extraction_reads_sheet_names_and_cells():
    openpyxl = pytest.importorskip("openpyxl")
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "売上"
    sheet.append(["商品", "数量"])
    sheet.append(["ノート", 12])
    output = BytesIO()
    workbook.save(output)

    text = _extract_text_from_xlsx(output.getvalue())

    assert "Sheet: 売上" in text
    assert "商品 | 数量" in text
    assert "ノート | 12" in text


def test_docx_extraction_includes_table_cells():
    docx = pytest.importorskip("docx")
    document = docx.Document()
    table = document.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "項目"
    table.cell(0, 1).text = "値"
    table.cell(1, 0).text = "合計"
    table.cell(1, 1).text = "120"
    output = BytesIO()
    document.save(output)

    text = _extract_text_from_docx(output.getvalue())

    assert "項目 | 値" in text
    assert "合計 | 120" in text


def test_pptx_extraction_includes_table_cells():
    pptx = pytest.importorskip("pptx")
    from pptx.util import Inches

    presentation = pptx.Presentation()
    slide = presentation.slides.add_slide(presentation.slide_layouts[6])
    shape = slide.shapes.add_table(2, 2, Inches(1), Inches(1), Inches(6), Inches(1))
    shape.table.cell(0, 0).text = "項目"
    shape.table.cell(0, 1).text = "値"
    shape.table.cell(1, 0).text = "合計"
    shape.table.cell(1, 1).text = "120"
    output = BytesIO()
    presentation.save(output)

    text = _extract_text_from_pptx(output.getvalue())

    assert "項目 | 値" in text
    assert "合計 | 120" in text
