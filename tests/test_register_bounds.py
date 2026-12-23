"""Schema checks for raw register requests."""

from typing import Any

import pytest
import voluptuous as vol

from custom_components.foxess_modbus.services.read_registers_service import _READ_SCHEMA
from custom_components.foxess_modbus.services.write_registers_service import _WRITE_SCHEMA

READ = {"inverter": "unit", "type": "holding", "start_address": 0, "count": 1}
WRITE = {"friendly_name": "unit", "start_address": 0, "values": "-1, 0,65535"}


@pytest.mark.parametrize(
    "changes",
    [
        {"count": 0},
        {"count": 126},
        {"count": True},
        {"count": 1.5},
        {"count": "1.0"},
        {"start_address": -1},
        {"start_address": 65536},
        {"start_address": 65535, "count": 2},
    ],
)
def test_bad_read(changes: dict[str, Any]) -> None:
    with pytest.raises(vol.Invalid):
        _READ_SCHEMA({**READ, **changes})


@pytest.mark.parametrize(
    "changes",
    [
        {"values": ""},
        {"values": "-32769"},
        {"values": "65536"},
        {"values": "a"},
        {"values": "1,,3"},
        {"values": "1,2,"},
        {"values": 1.5},
        {"values": False},
        {"values": "0," * 123 + "1"},
        {"values": " " * 2048 + "2"},
        {"start_address": 65534},
        {"start_address": -1},
    ],
)
def test_bad_write(changes: dict[str, Any]) -> None:
    with pytest.raises(vol.Invalid):
        _WRITE_SCHEMA({**WRITE, **changes})


def test_valid_boundaries() -> None:
    assert _READ_SCHEMA({**READ, "start_address": "65411", "count": "125"})["count"] == 125
    assert (
        _WRITE_SCHEMA({**WRITE, "start_address": 65413, "values": ",".join(["-32768"] * 123)})["values"]
        == [-32768] * 123
    )
    assert _WRITE_SCHEMA({**WRITE, "start_address": 65535, "values": 0})["values"] == [0]
