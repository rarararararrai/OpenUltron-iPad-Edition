"""Tests for document upload extraction and optional knowledge indexing."""

from io import BytesIO

import pytest
from starlette.datastructures import UploadFile

from ultron.server import upload_router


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
