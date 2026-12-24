"""Hosted startup must not probe an Ollama instance that is not deployed."""

from ultron.server.assistant_tools import _should_warm_local_vision


def test_minimal_server_skips_local_vision_preload(monkeypatch):
    monkeypatch.setenv("OPENJARVIS_MINIMAL_SERVER", "true")
    assert _should_warm_local_vision() is False


def test_desktop_mode_keeps_local_vision_preload(monkeypatch):
    monkeypatch.delenv("OPENJARVIS_MINIMAL_SERVER", raising=False)
    assert _should_warm_local_vision() is True
