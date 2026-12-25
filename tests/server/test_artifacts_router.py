"""Tests for assistant document export helpers."""

import pytest
from pydantic import ValidationError

from ultron.server.artifacts_router import (
    ExportRequest,
    _make_docx,
    _make_pdf,
    _make_pptx,
    _paragraph_lines,
    _safe_filename,
)


def test_safe_filename_removes_path_and_unsafe_characters():
    assert _safe_filename("../../報告書: 2026") == "報告書-2026"


def test_markdown_lines_are_classified_for_document_layout():
    assert list(_paragraph_lines("# Title\n\n## Section\n- item\n1. next")) == [
        ("h1", "Title"),
        ("blank", ""),
        ("h2", "Section"),
        ("bullet", "item"),
        ("number", "next"),
    ]


def test_export_request_rejects_unsupported_formats():
    with pytest.raises(ValidationError):
        ExportRequest(content="hello", format="exe")



def test_docx_export_produces_a_word_package():
    pytest.importorskip("docx")
    result = _make_docx("# 仕様書\n\n## 概要\n本文です。")
    assert result.startswith(b"PK")


def test_pdf_export_produces_a_japanese_capable_pdf():
    pytest.importorskip("reportlab")
    result = _make_pdf("# 報告書\n\n本文です。")
    assert result.startswith(b"%PDF")


def test_pptx_export_produces_a_powerpoint_package():
    pytest.importorskip("pptx")
    result = _make_pptx("# 発表資料\n\n## 概要\n- 要点")
    assert result.startswith(b"PK")
