"""Tests for assistant document export helpers."""

import pytest
from pydantic import ValidationError

from ultron.server.artifacts_router import (
    ExportRequest,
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
