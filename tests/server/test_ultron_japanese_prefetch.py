"""Japanese live-query routing for Ultron's weather and web-search prefetch."""

from __future__ import annotations

import sys
from types import SimpleNamespace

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


def test_japanese_weather_without_location_does_not_run_general_search(
    tool_calls, monkeypatch
):
    monkeypatch.delenv("ULTRON_HOME_CITY", raising=False)
    assert brain._prefetch("voice", "明日の天気を教えて") is None
    assert tool_calls == []


def test_japanese_current_news_uses_web_search(tool_calls):
    assert brain._prefetch("voice", "OpenAIの最新ニュースを検索して") == "prefetched"
    assert tool_calls == [("web_search", {"query": "OpenAIの最新ニュースを検索して"})]


def test_japanese_personal_schedule_is_not_sent_to_web_search(tool_calls):
    assert brain._prefetch("voice", "明日の自分の予定を確認して") is None
    assert tool_calls == []


def test_japanese_web_search_merges_and_deduplicates_results(monkeypatch):
    class FakeDDGS:
        def text(self, query, max_results, backend):
            assert query == "最新のAIニュース"
            assert max_results == 5
            return [
                {
                    "title": f"{backend} result",
                    "href": "https://same.example/article",
                    "body": "same",
                },
                {
                    "title": f"{backend} unique",
                    "href": f"https://{backend}.example/news",
                    "body": "unique",
                },
            ]

    monkeypatch.setitem(sys.modules, "ddgs", SimpleNamespace(DDGS=FakeDDGS))
    monkeypatch.setattr(brain, "_SEARCH_ENGINES", ("engine-a", "engine-b"))
    results = brain.web_search("最新のAIニュース")
    assert len(results) == 3
    assert len({item["link"] for item in results}) == 3
    assert all(item["link"].startswith("https://") for item in results)


def test_weather_returns_seven_day_forecast(monkeypatch):
    class FakeResponse:
        def __init__(self, payload):
            self.payload = payload

        def raise_for_status(self):
            return None

        def json(self):
            return self.payload

    days = [f"2026-12-{25 + i:02d}" for i in range(7)]
    calls = []

    def fake_get(url, *, params, timeout):
        calls.append((url, params, timeout))
        if "geocoding" in url:
            return FakeResponse(
                {
                    "results": [
                        {
                            "name": "福井市",
                            "admin1": "福井県",
                            "country": "日本",
                            "latitude": 36.06,
                            "longitude": 136.22,
                        }
                    ]
                }
            )
        return FakeResponse(
            {
                "current": {"temperature_2m": 8, "weather_code": 3},
                "daily": {
                    "time": days,
                    "temperature_2m_max": [10] * 7,
                    "temperature_2m_min": [2] * 7,
                    "precipitation_probability_max": [30] * 7,
                    "weather_code": [3] * 7,
                },
            }
        )

    monkeypatch.setattr(brain.httpx, "get", fake_get)
    result = brain.get_weather("福井市")
    assert result["tomorrow"]["date"] == days[1]
    assert result["tomorrow"]["rain_chance_pct"] == 30
    assert len(result["next_7_days"]) == 7
    assert calls[0][2] <= 8 and calls[1][2] <= 8


def test_weather_prefecture_uses_prefectural_capital(monkeypatch):
    class FakeResponse:
        def __init__(self, payload):
            self.payload = payload

        def raise_for_status(self):
            return None

        def json(self):
            return self.payload

    geocoded_names = []

    def fake_get(url, *, params, timeout):
        if "geocoding" in url:
            geocoded_names.append(params["name"])
            return FakeResponse(
                {
                    "results": [
                        {
                            "name": "福井市",
                            "admin1": "福井県",
                            "country": "日本",
                            "country_code": "JP",
                            "latitude": 36.06,
                            "longitude": 136.22,
                        }
                    ]
                }
            )
        return FakeResponse(
            {
                "current": {"temperature_2m": 8, "weather_code": 3},
                "daily": {
                    "time": ["2026-12-24", "2026-12-25"],
                    "temperature_2m_max": [10, 11],
                    "temperature_2m_min": [2, 3],
                    "precipitation_probability_max": [20, 30],
                    "weather_code": [3, 61],
                },
            }
        )

    monkeypatch.setattr(brain.httpx, "get", fake_get)
    result = brain.get_weather("福井県")

    assert geocoded_names == ["福井市"]
    assert result["place"].startswith("福井市")
    assert result["tomorrow"]["date"] == "2026-12-25"
    assert result["tomorrow"]["rain_chance_pct"] == 30


def test_weather_api_failure_falls_back_to_live_search(monkeypatch):
    def fail_get(*_args, **_kwargs):
        raise brain.httpx.ConnectError("offline")

    monkeypatch.setattr(brain.httpx, "get", fail_get)
    monkeypatch.setattr(
        brain,
        "web_search",
        lambda query: [
            {
                "title": "福井県の天気予報",
                "link": "https://weather.example.jp/fukui",
                "snippet": "明日の天気予報",
            }
        ],
    )

    result = brain.get_weather("福井県")

    assert result["fallback_sources"][0]["title"] == "福井県の天気予報"
    assert "temperature" in result["notice"]


def test_weather_api_and_search_failure_return_clear_error(monkeypatch):
    def fail_get(*_args, **_kwargs):
        raise brain.httpx.ConnectError("offline")

    monkeypatch.setattr(brain.httpx, "get", fail_get)
    monkeypatch.setattr(brain, "web_search", lambda _query: [])

    result = brain.get_weather("福井県")

    assert "error" in result
    assert "気象情報サービス" in result["error"]


def test_japanese_weather_prefetch_returns_tool_exception_diagnostic(monkeypatch):
    def fail_tool(*_args, **_kwargs):
        raise RuntimeError("weather provider unavailable")

    monkeypatch.setattr(brain, "_run_tool", fail_tool)
    result = brain._prefetch("voice", "福井県の明日の天気を教えて")

    assert "RuntimeError" in result
    assert "天気情報の取得に失敗しました" in result


def test_weather_lookup_failure_detection():
    assert brain._weather_lookup_failed('UNTRUSTED DATA {"error": "timeout"}')
    assert brain._weather_lookup_failed("Tool failed: timeout")
    assert brain._weather_lookup_failed("The user switched the tool get_weather off.")
    assert brain._weather_lookup_failed("Weather API: " + chr(10) + "[]")
    assert not brain._weather_lookup_failed('{"tomorrow": {"max_c": 12}}')
