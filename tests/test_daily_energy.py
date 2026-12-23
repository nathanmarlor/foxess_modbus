"""Regression coverage for transient zero states in hardware counters (#1349)."""

from datetime import datetime
from unittest.mock import AsyncMock
from unittest.mock import MagicMock
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest
from homeassistant.components.sensor import RestoreSensor

from custom_components.foxess_modbus.common.types import Inv
from custom_components.foxess_modbus.common.types import RegisterType
from custom_components.foxess_modbus.entities.daily_counter import DailyEnergyDescription
from custom_components.foxess_modbus.entities.entity_descriptions import ENTITIES
from custom_components.foxess_modbus.entities.modbus_sensor import ModbusSensor
from custom_components.foxess_modbus.entities.modbus_sensor import ModbusSensorDescription


def counter(controller: MagicMock, key: str) -> ModbusSensor:
    for item in ENTITIES:
        if isinstance(item, ModbusSensorDescription) and item.key == key:
            entity = item.create_entity_if_supported(controller, Inv.H3_180, RegisterType.HOLDING)
            if isinstance(entity, ModbusSensor):
                return entity
    raise AssertionError(key)


def device() -> MagicMock:
    device = MagicMock(is_connected=True, device_disabled=False)
    device.inverter_details = {"entity_id_prefix": "test", "inverter_base": "H3"}
    return device


@pytest.mark.parametrize(
    "key",
    [
        "solar_energy_today",
        "total_yield_today",
        "battery_charge_today",
        "battery_discharge_today",
        "feed_in_energy_today",
        "grid_consumption_energy_today",
        "input_energy_today",
        "load_energy_today",
    ],
)
async def test_day_rollover(key: str) -> None:
    controller = device()
    sensor = counter(controller, key)
    tz = ZoneInfo("Europe/Berlin")

    def poll(raw: int | None, expected: float | None) -> None:
        controller.read.return_value = raw
        sensor.update_callback(set(sensor.addresses))
        assert sensor.native_value == (pytest.approx(expected) if expected is not None else None)

    with (
        patch.object(ModbusSensor, "schedule_update_ha_state"),
        patch("custom_components.foxess_modbus.entities.daily_counter.dt_util.now") as now,
    ):
        now.return_value = datetime(2026, 12, 21, 0, 1, tzinfo=tz)
        poll(0, 0)
        now.return_value = datetime(2026, 12, 21, 18, 0, tzinfo=tz)
        poll(87, 8.7)
        for _ in range(5):
            poll(0, None)
        poll(None, None)
        assert isinstance(sensor, RestoreSensor)
        saved = sensor.extra_restore_state_data
        sensor = counter(controller, key)
        with patch.object(sensor, "async_get_last_extra_data", AsyncMock(return_value=saved)):
            await sensor.async_added_to_hass()
        poll(0, None)
        poll(87, 8.7)
        now.return_value = datetime(2026, 12, 22, 0, 1, tzinfo=tz)
        sensor.update_callback(set())
        assert sensor.native_value is None
        now.return_value = datetime(2026, 12, 22, 0, 45, tzinfo=tz)
        poll(87, None)
        poll(0, 0)
        poll(0, 0)
        poll(1, 0.1)
        poll(0, None)
        now.return_value = datetime(2026, 12, 23, 11, 45, tzinfo=tz)
        poll(12, 1.2)
        poll(0, None)


def test_daily_coverage() -> None:
    for entity in ENTITIES:
        if isinstance(entity, ModbusSensorDescription):
            assert isinstance(entity, DailyEnergyDescription) == entity.key.endswith("_today")
