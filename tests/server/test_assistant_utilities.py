"""Safety and correctness tests for Ultron's deterministic utility tools."""

from __future__ import annotations

import pytest

from ultron.server import assistant_utilities as utilities


@pytest.mark.parametrize(
    ("expression", "expected"),
    [
        ("2 + 3 * 4", 14),
        ("sqrt(81) + 2**3", 17),
        ("pi * 2", pytest.approx(6.283185307179586)),
        ("round(2.345, 2)", 2.35),
    ],
)
def test_calculate(expression: str, expected: float) -> None:
    assert utilities.calculate(expression)["result"] == expected


@pytest.mark.parametrize(
    "expression",
    [
        "__import__('os').system('echo unsafe')",
        "open('/etc/passwd').read()",
        "x + 1",
        "2 ** 100000",
        "1 / 0",
    ],
)
def test_calculate_rejects_unsafe_or_invalid_expressions(expression: str) -> None:
    with pytest.raises((ValueError, ZeroDivisionError, OverflowError)):
        utilities.calculate(expression)


def test_convert_units_length_mass_and_temperature() -> None:
    assert utilities.convert_units(10, "km", "m")["result"] == 10000
    assert utilities.convert_units(2, "lb", "kg")["result"] == pytest.approx(0.90718474)
    assert utilities.convert_units(0, "Celsius", "Fahrenheit")[
        "result"
    ] == pytest.approx(32)


def test_convert_units_rejects_incompatible_units() -> None:
    with pytest.raises(ValueError, match="Unsupported"):
        utilities.convert_units(10, "km", "kg")


def test_get_local_time_defaults_to_japan() -> None:
    result = utilities.get_local_time()
    assert result["timezone"] == "Asia/Tokyo"
    assert result["utc_offset"] == "+0900"
    assert len(result["date"]) == 10
    assert len(result["time"]) == 8


def test_get_local_time_rejects_unknown_timezone() -> None:
    with pytest.raises(ValueError, match="Unknown timezone"):
        utilities.get_local_time("Not/A_Real_Zone")


def test_convert_currency_uses_live_reference_rate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeResponse:
        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict:
            return {"date": "2026-12-24", "rates": {"JPY": 150.0}}

    calls = []

    def fake_get(url: str, *, params: dict, timeout: float):
        calls.append((url, params, timeout))
        return FakeResponse()

    monkeypatch.setattr(utilities.httpx, "get", fake_get)
    result = utilities.convert_currency(2, "USD", "JPY")
    assert result["converted"] == 300
    assert result["rate_date"] == "2026-12-24"
    assert calls[0][1] == {"from": "USD", "to": "JPY"}
    assert calls[0][2] <= 8


def test_utility_tools_are_registered() -> None:
    from ultron.server import ultron_brain

    names = {tool["function"]["name"] for tool in ultron_brain._all_tools()}
    assert utilities.NAMES <= names
