"""Japanese live-query routing for Ultron's weather and web-search prefetch."""

from __future__ import annotations

import pytest

from ultron.server import ultron_brain as brain


@pytest.fixture
def tool_calls(monkeypatch: pytest.MonkeyPatch):
    calls: list[tuple[str, dict[str, str]]] = []

    def fake_run(_conv: str, name: str, args: dict[str, str], _said: str = "") -> str:
        calls.append((name, args))
        return "prefetched"

    monkeypatch.setattr(brain, "_run_tool", fake_run)
    return calls


@pytest.mark.parametrize(
    ("question", "location"),
    [
        ("福井県の明日の天気を教えて", "福井県"),
        ("明日の福井市の天気は？", "福井市"),
        ("福井の明日の天気を調べて", "福井"),
    ],
)
def test_japanese_weather_queries_prefetch_weather(tool_calls, question, location):
    assert brain._prefetch("voice", question) == "prefetched"
    assert tool_calls == [("get_weather", {"location": location})]


def test_japanese_weather_uses_configured_home_city(tool_calls, monkeypatch):
    monkeypatch.setenv("ULTRON_HOME_CITY", "福井市")
    assert brain._prefetch("voice", "明日の天気を教えて") == "prefetched"
    assert tool_calls == [("get_weather", {"location": "福井市"})]


def test_japanese_weather_without_location_does_not_run_general_search(tool_calls, monkeypatch):
    monkeypatch.delenv("ULTRON_HOME_CITY", raising=False)
    assert brain._prefetch("voice", "明日の天気を教えて") is None
    assert tool_calls == []


def test_japanese_current_news_uses_web_search(tool_calls):
    assert brain._prefetch("voice", "OpenAIの最新ニュースを検索して") == "prefetched"
    assert tool_calls == [("web_search", {"query": "OpenAIの最新ニュースを検索して"})]


def test_japanese_personal_schedule_is_not_sent_to_web_search(tool_calls):
    assert brain._prefetch("voice", "明日の自分の予定を確認して") is None
    assert tool_calls == []
