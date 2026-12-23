"""Regression coverage for transient zero states in hardware counters (#1349)."""

from unittest.mock import AsyncMock
from unittest.mock import MagicMock
from unittest.mock import patch

import pytest
from homeassistant.components.sensor import SensorEntity

from custom_components.foxess_modbus.common.types import Inv
from custom_components.foxess_modbus.common.types import RegisterType
from custom_components.foxess_modbus.entities.entity_descriptions import ENTITIES
from custom_components.foxess_modbus.entities.modbus_battery_sensor import ModbusBatterySensor
from custom_components.foxess_modbus.entities.modbus_sensor import LIFETIME_ENERGY_KEYS
from custom_components.foxess_modbus.entities.modbus_sensor import LifetimeEnergySensor
from custom_components.foxess_modbus.entities.modbus_sensor import ModbusSensor
from custom_components.foxess_modbus.entities.modbus_sensor import ModbusSensorDescription


def counter(controller: MagicMock, key: str) -> ModbusSensor:
    bms = key.startswith("bms_")
    for item in ENTITIES:
        if isinstance(item, ModbusSensorDescription) and item.key == key:
            entity = item.create_entity_if_supported(
                controller, Inv.H1_G1 if bms else Inv.H3_180, RegisterType.INPUT if bms else RegisterType.HOLDING
            )
            if isinstance(entity, ModbusSensor):
                return entity
    raise AssertionError(key)


def device() -> MagicMock:
    device = MagicMock(is_connected=True, device_disabled=False)
    device.inverter_details = {"entity_id_prefix": "test", "inverter_base": "H3"}
    return device


@pytest.mark.parametrize("key", sorted(LIFETIME_ENERGY_KEYS))
def test_lifetime_zero_burst_and_reset(key: str) -> None:
    controller = device()
    sensor = counter(controller, key)
    assert isinstance(sensor, LifetimeEnergySensor)
    if key == "bms_watthours_total":
        assert isinstance(sensor, ModbusBatterySensor)
    with patch.object(sensor, "schedule_update_ha_state"):

        def update(raw: int | None) -> None:
            controller.read.side_effect = lambda address, **_kw: raw if isinstance(address, list) else 1
            sensor.update_callback(set(sensor.addresses))

        update(0)
        assert sensor.native_value == 0
        update(10)
        original = sensor.native_value
        assert original
        update(None)
        assert sensor.native_value is None
        for _ in range(200):
            update(0)
            assert sensor.native_value is None

        update(10)
        assert sensor.native_value == original
        update(1)
        assert sensor.native_value == pytest.approx(float(original) / 10)


async def test_restore_during_bad_read() -> None:
    controller = device()
    original = counter(controller, "solar_energy_total")
    assert isinstance(original, LifetimeEnergySensor)
    with patch.object(original, "schedule_update_ha_state"):
        for value in (123, 0):
            controller.read.return_value = value
            original.update_callback(set(original.addresses))
    assert original.native_value is None
    restored = counter(controller, "solar_energy_total")
    assert isinstance(restored, LifetimeEnergySensor)
    with patch.object(
        restored, "async_get_last_sensor_data", AsyncMock(return_value=original.extra_restore_state_data)
    ):
        await restored.async_added_to_hass()
    assert restored.native_value is None
    restored.update_callback(set(restored.addresses))
    assert restored.native_value is None


def test_only_hardware_lifetime_energy_uses_guard() -> None:
    keys = {
        d.key
        for d in ENTITIES
        if isinstance(d, ModbusSensorDescription) and d.entity_type == SensorEntity and d.key.endswith("_total")
    }
    assert keys == LIFETIME_ENERGY_KEYS
