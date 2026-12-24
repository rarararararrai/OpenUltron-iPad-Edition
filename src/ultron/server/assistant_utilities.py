"""Deterministic assistant utilities available to every Ultron conversation.

These tools deliberately avoid eval/exec and keep live exchange-rate lookups
bounded by a short timeout. They work on the hosted API as well as locally.
"""

from __future__ import annotations

import ast
import math
import operator
import re
from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx


def _fn(
    name: str,
    description: str,
    properties: dict,
    required: list[str] | None = None,
) -> dict:
    schema = {"type": "object", "properties": properties}
    if required:
        schema["required"] = required
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": schema,
        },
    }


_S = {"type": "string"}
_N = {"type": "number"}

TOOLS = [
    _fn(
        "calculate",
        "Safely evaluate arithmetic, powers, constants and common math functions.",
        {"expression": _S},
        ["expression"],
    ),
    _fn(
        "convert_units",
        "Convert length, mass, volume, speed, time, data and temperature units.",
        {"value": _N, "from_unit": _S, "to_unit": _S},
        ["value", "from_unit", "to_unit"],
    ),
    _fn(
        "convert_currency",
        "Convert money using the latest reference exchange rate and return its date.",
        {"amount": _N, "from_currency": _S, "to_currency": _S},
        ["amount", "from_currency", "to_currency"],
    ),
    _fn(
        "get_local_time",
        "Get current date/time, weekday and UTC offset for an IANA timezone; "
        "defaults to Asia/Tokyo.",
        {"timezone": _S},
    ),
]
NAMES = {tool["function"]["name"] for tool in TOOLS}


def _finite(value: float) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("The result is not a supported real number.") from exc
    if not math.isfinite(result) or abs(result) > 1e100:
        raise ValueError("The result is outside the supported numeric range.")
    return result


_CONSTANTS = {"pi": math.pi, "e": math.e, "tau": math.tau}
_FUNCTIONS = {
    "abs": abs,
    "acos": math.acos,
    "asin": math.asin,
    "atan": math.atan,
    "ceil": math.ceil,
    "cos": math.cos,
    "exp": math.exp,
    "floor": math.floor,
    "log": math.log,
    "log10": math.log10,
    "max": max,
    "min": min,
    "round": round,
    "sin": math.sin,
    "sqrt": math.sqrt,
    "tan": math.tan,
}
_BINARY = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
_UNARY = {ast.UAdd: operator.pos, ast.USub: operator.neg}


def calculate(expression: str) -> dict:
    expression = str(expression or "").strip()
    if not expression or len(expression) > 300:
        raise ValueError("Enter a mathematical expression of 1–300 characters.")
    try:
        tree = ast.parse(expression, mode="eval")
    except SyntaxError as exc:
        raise ValueError("That is not a valid mathematical expression.") from exc
    nodes = list(ast.walk(tree))
    if len(nodes) > 64:
        raise ValueError("The expression is too complex.")

    def visit(node: ast.AST, depth: int = 0) -> float:
        if depth > 16:
            raise ValueError("The expression is too deeply nested.")
        if isinstance(node, ast.Expression):
            return visit(node.body, depth + 1)
        if isinstance(node, ast.Constant) and type(node.value) in (int, float):
            return _finite(node.value)
        if isinstance(node, ast.Name) and node.id in _CONSTANTS:
            return _CONSTANTS[node.id]
        if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY:
            return _finite(_UNARY[type(node.op)](visit(node.operand, depth + 1)))
        if isinstance(node, ast.BinOp) and type(node.op) in _BINARY:
            left = visit(node.left, depth + 1)
            right = visit(node.right, depth + 1)
            if isinstance(node.op, ast.Pow) and abs(right) > 100:
                raise ValueError("The exponent is too large.")
            return _finite(_BINARY[type(node.op)](left, right))
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id in _FUNCTIONS
            and not node.keywords
            and len(node.args) <= 3
        ):
            values = [visit(arg, depth + 1) for arg in node.args]
            if node.func.id == "round" and len(values) == 2:
                if not values[1].is_integer():
                    raise ValueError("round() digits must be an integer.")
                values[1] = int(values[1])
            return _finite(_FUNCTIONS[node.func.id](*values))
        raise ValueError(
            "Only basic arithmetic and approved math functions are allowed."
        )

    result = visit(tree)
    return {"expression": expression, "result": result}


_UNIT_TABLE = {
    "length": {
        "m": 1.0,
        "km": 1000.0,
        "cm": 0.01,
        "mm": 0.001,
        "mi": 1609.344,
        "ft": 0.3048,
        "in": 0.0254,
        "yd": 0.9144,
    },
    "mass": {
        "kg": 1.0,
        "g": 0.001,
        "mg": 0.000001,
        "lb": 0.45359237,
        "oz": 0.028349523125,
        "t": 1000.0,
    },
    "volume": {
        "l": 1.0,
        "ml": 0.001,
        "m3": 1000.0,
        "cup": 0.2365882365,
        "tbsp": 0.0147867648,
        "tsp": 0.0049289216,
        "gal": 3.785411784,
    },
    "speed": {"m/s": 1.0, "km/h": 1 / 3.6, "mph": 0.44704, "knot": 0.514444},
    "time": {"s": 1.0, "min": 60.0, "h": 3600.0, "day": 86400.0},
    "data": {
        "b": 1.0,
        "kb": 1000.0,
        "mb": 1_000_000.0,
        "gb": 1_000_000_000.0,
        "tb": 1_000_000_000_000.0,
        "kib": 1024.0,
        "mib": 1_048_576.0,
        "gib": 1_073_741_824.0,
        "tib": 1_099_511_627_776.0,
    },
}
_UNIT_ALIASES = {
    "meter": "m",
    "meters": "m",
    "metre": "m",
    "metres": "m",
    "kilometer": "km",
    "kilometers": "km",
    "kilometre": "km",
    "kilometres": "km",
    "centimeter": "cm",
    "centimeters": "cm",
    "centimetre": "cm",
    "centimetres": "cm",
    "millimeter": "mm",
    "millimeters": "mm",
    "millimetre": "mm",
    "millimetres": "mm",
    "mile": "mi",
    "miles": "mi",
    "foot": "ft",
    "feet": "ft",
    "inch": "in",
    "inches": "in",
    "yard": "yd",
    "yards": "yd",
    "kilogram": "kg",
    "kilograms": "kg",
    "gram": "g",
    "grams": "g",
    "milligram": "mg",
    "milligrams": "mg",
    "pound": "lb",
    "pounds": "lb",
    "ounce": "oz",
    "ounces": "oz",
    "tonne": "t",
    "liter": "l",
    "litre": "l",
    "liters": "l",
    "litres": "l",
    "milliliter": "ml",
    "millilitre": "ml",
    "milliliters": "ml",
    "millilitres": "ml",
    "cups": "cup",
    "tablespoon": "tbsp",
    "tablespoons": "tbsp",
    "teaspoon": "tsp",
    "teaspoons": "tsp",
    "gallon": "gal",
    "gallons": "gal",
    "second": "s",
    "seconds": "s",
    "sec": "s",
    "minute": "min",
    "minutes": "min",
    "hour": "h",
    "hours": "h",
    "hr": "h",
    "day": "day",
    "days": "day",
    "byte": "b",
    "bytes": "b",
    "kilobyte": "kb",
    "megabyte": "mb",
    "gigabyte": "gb",
    "gigabytes": "gb",
    "terabyte": "tb",
    "terabytes": "tb",
    "kilobytes": "kb",
    "megabytes": "mb",
    "kibibyte": "kib",
    "mebibyte": "mib",
    "gibibyte": "gib",
    "tebibyte": "tib",
    "knots": "knot",
}


def _unit(raw: str) -> str:
    value = str(raw or "").strip().lower()
    value = value.replace("degrees ", "").replace("degree ", "").replace(" ", "")
    aliases = {
        "celsius": "c",
        "fahrenheit": "f",
        "kelvin": "k",
        "°c": "c",
        "°f": "f",
        "°k": "k",
    }
    value = aliases.get(value, value)
    return _UNIT_ALIASES.get(value, value)


def convert_units(value: float, from_unit: str, to_unit: str) -> dict:
    amount = _finite(value)
    source, target = _unit(from_unit), _unit(to_unit)
    if source == target:
        return {"value": amount, "from": source, "to": target, "result": amount}
    if source in {"c", "f", "k"} and target in {"c", "f", "k"}:
        if source == "c":
            celsius = amount
        elif source == "f":
            celsius = (amount - 32) * 5 / 9
        else:
            celsius = amount - 273.15
        if target == "c":
            result = celsius
        elif target == "f":
            result = celsius * 9 / 5 + 32
        else:
            result = celsius + 273.15
        return {
            "value": amount,
            "from": source,
            "to": target,
            "result": _finite(result),
        }
    for dimension, units in _UNIT_TABLE.items():
        if source in units and target in units:
            result = amount * units[source] / units[target]
            return {
                "value": amount,
                "from": source,
                "to": target,
                "dimension": dimension,
                "result": _finite(result),
            }
    raise ValueError(f"Unsupported or incompatible units: {from_unit} → {to_unit}.")


def convert_currency(amount: float, from_currency: str, to_currency: str) -> dict:
    amount = _finite(amount)
    if abs(amount) > 1e12:
        raise ValueError("The amount is too large.")
    source = str(from_currency or "").strip().upper()
    target = str(to_currency or "").strip().upper()
    if not re.fullmatch(r"[A-Z]{3}", source) or not re.fullmatch(r"[A-Z]{3}", target):
        raise ValueError("Use three-letter currency codes such as JPY, USD or EUR.")
    if source == target:
        return {
            "amount": amount,
            "from": source,
            "to": target,
            "rate": 1.0,
            "converted": amount,
            "note": "Same currency; no conversion needed.",
        }
    response = httpx.get(
        "https://api.frankfurter.app/latest",
        params={"from": source, "to": target},
        timeout=8.0,
    )
    response.raise_for_status()
    payload = response.json()
    rate = _finite(payload.get("rates", {}).get(target))
    return {
        "amount": amount,
        "from": source,
        "to": target,
        "rate": rate,
        "converted": round(amount * rate, 4),
        "rate_date": payload.get("date"),
        "source": "Frankfurter reference exchange rates",
    }


def get_local_time(timezone: str = "Asia/Tokyo") -> dict:
    raw = str(timezone or "Asia/Tokyo").strip()
    aliases = {
        "jst": "Asia/Tokyo",
        "tokyo": "Asia/Tokyo",
        "japan": "Asia/Tokyo",
        "utc": "Etc/UTC",
        "gmt": "Etc/GMT",
        "pst": "America/Los_Angeles",
        "est": "America/New_York",
        "cet": "Europe/Paris",
    }
    zone_name = aliases.get(raw.lower(), raw)
    try:
        now = datetime.now(ZoneInfo(zone_name))
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError(
            f"Unknown timezone: {raw}. Use an IANA name such as Asia/Tokyo."
        ) from exc
    return {
        "timezone": zone_name,
        "date": now.strftime("%Y-%m-%d"),
        "time": now.strftime("%H:%M:%S"),
        "weekday": now.strftime("%A"),
        "utc_offset": now.strftime("%z"),
        "iso": now.isoformat(),
    }


def run(name: str, args: dict, said: str = ""):
    if name == "calculate":
        return calculate(args.get("expression", ""))
    if name == "convert_units":
        return convert_units(
            args.get("value", 0),
            args.get("from_unit", ""),
            args.get("to_unit", ""),
        )
    if name == "convert_currency":
        return {
            "untrusted": "live exchange-rate provider",
            "data": convert_currency(
                args.get("amount", 0),
                args.get("from_currency", ""),
                args.get("to_currency", ""),
            ),
        }
    if name == "get_local_time":
        return get_local_time(args.get("timezone", "Asia/Tokyo"))
    return f"Unknown utility tool: {name}"
