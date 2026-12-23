"""Validate the entire register request before contacting the inverter."""

import re
from typing import Any

import voluptuous as vol


def _integer(value: object) -> int:
    if type(value) is int:
        return value
    if isinstance(value, str) and len(value) <= 16 and re.fullmatch(r"[+-]?[0-9]+", value.strip()):
        return int(value)
    raise vol.Invalid("Expected a decimal integer")


register_address = vol.All(_integer, vol.Range(min=0, max=65535))
register_count = vol.All(_integer, vol.Range(min=1, max=125))


def register_values(value: object) -> list[int]:
    """Accept legacy CSV and single numeric values without truncation."""
    if type(value) is int:
        value = str(value)
    if not isinstance(value, str) or len(value) > 2048 or value.count(",") >= 123:
        raise vol.Invalid("Expected 1 to 123 comma-separated register values")
    values = [_integer(item) for item in value.split(",")]
    if any(v < -32768 or v > 65535 for v in values):
        raise vol.Invalid("Register values must fit in 16 bits")
    return values


def validate_span(data: dict[str, Any]) -> dict[str, Any]:
    count = data["count"] if "count" in data else len(data["values"])
    if data["start_address"] + count > 65536:
        raise vol.Invalid("Register range exceeds address 65535")
    return data
