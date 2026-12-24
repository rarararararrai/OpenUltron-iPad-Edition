"""Diagnostics for optional inference-engine imports."""

from __future__ import annotations

import logging
from unittest import mock


def test_optional_engine_import_errors_are_logged(caplog) -> None:
    import ultron.engine._discovery as discovery_module

    caplog.set_level(logging.DEBUG, logger="ultron.engine")
    with mock.patch.object(
        discovery_module.importlib,
        "import_module",
        side_effect=ImportError("renamed SDK symbol"),
    ):
        discovery_module._register_optional_engines()

    assert "Optional engine 'cloud' unavailable: renamed SDK symbol" in caplog.text
    assert "Optional engine 'litellm' unavailable: renamed SDK symbol" in caplog.text
    assert "Optional engine 'gemma_cpp' unavailable: renamed SDK symbol" in caplog.text
