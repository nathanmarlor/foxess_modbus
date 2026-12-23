"""H3 Classic telemetry on both sides of the manager 1.93 boundary."""

from unittest.mock import AsyncMock
from unittest.mock import MagicMock
from unittest.mock import patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from custom_components.foxess_modbus.common.entity_controller import EntityController
from custom_components.foxess_modbus.common.types import Inv
from custom_components.foxess_modbus.common.types import RegisterType
from custom_components.foxess_modbus.entities.entity_descriptions import ENTITIES
from custom_components.foxess_modbus.entities.h3_pv_sensor import H3PVSensor
from custom_components.foxess_modbus.entities.h3_pv_sensor import PVDescription
from custom_components.foxess_modbus.entities.h3_pv_sensor import uses_new_pv_map
from custom_components.foxess_modbus.entities.modbus_sensor import ModbusSensor
from custom_components.foxess_modbus.inverter_profiles import inverter_connection_type_profile_from_config
from custom_components.foxess_modbus.modbus_controller import ModbusController


def controller_for(registers: dict[int, int], model: str = "H3") -> MagicMock:
    controller = MagicMock()
    controller.inverter_details = {"inverter_base": model, "entity_id_prefix": "unit", "unique_id_prefix": "Unit"}

    def read(address: int | list[int], *, signed: bool) -> int | None:
        if isinstance(address, int):
            return registers.get(address)
        if not address or any(a not in registers for a in address):
            return None
        raw = sum(registers[a] << (16 * i) for i, a in enumerate(address))
        bits = len(address) * 16
        return raw - (1 << bits) if signed and raw >= (1 << (bits - 1)) else raw

    controller.read.side_effect = read
    return controller


def sensors(controller: EntityController, model: Inv = Inv.H3_180) -> dict[str, ModbusSensor]:
    result = {}
    for factory in ENTITIES:
        if isinstance(factory, PVDescription):
            sensor = factory.create_entity_if_supported(controller, model, RegisterType.HOLDING)
            if isinstance(sensor, ModbusSensor):
                result[factory.key] = sensor
    return result


@pytest.mark.parametrize("version", [None, 0, 197, 0x0192, 0x019A, 0xFFFF])
def test_legacy_or_invalid(version: int | None) -> None:
    assert not uses_new_pv_map(version)


@pytest.mark.parametrize("version", [0x193, 0x195, 0x197, 0x200])
def test_pv_map(version: int) -> None:
    registers = {30018: version, 39070: 5179, 39071: 20, 39072: 3562, 39073: 30, 39281: 0, 39282: 108}
    controller = controller_for(registers)
    items = sensors(controller)
    with patch.object(H3PVSensor, "schedule_update_ha_state"):
        for item in items.values():
            item.update_callback(set(item.addresses))
    assert items["pv1_voltage"].native_value == pytest.approx(517.9)
    assert items["pv1_current"].native_value == pytest.approx(0.2)
    assert items["pv2_voltage"].native_value == pytest.approx(356.2)
    assert items["pv2_current"].native_value == pytest.approx(0.3)
    assert items["pv2_power"].native_value == pytest.approx(0.108)
    assert items["pv1_power"].native_value is None


@pytest.mark.parametrize(
    ("h10", "h8", "legacy", "total"), [(151, 108, 69, 259), (141, 107, 51, 248), (145, 111, 62, 256)]
)
def test_parallel_samples(h10: int, h8: int, legacy: int, total: int) -> None:
    watts = 0.0
    for actual, old in ((h10, legacy), (h8, 0)):
        controller = controller_for({30018: 407, 31002: old, 39119: old, 39279: 0, 39280: actual})
        sensor = sensors(controller)["pv1_power"]
        assert sensor.addresses == [39280, 39279]
        with patch.object(H3PVSensor, "schedule_update_ha_state"):
            sensor.update_callback(set(sensor.addresses))
        value = sensor.native_value
        assert isinstance(value, int | float)
        watts += value * 1000
    assert watts == pytest.approx(total)


def test_switch_subscriptions() -> None:
    registers = {31001: 3, 39071: 20}
    controller = controller_for(registers)
    sensor = sensors(controller)["pv1_current"]
    identity = sensor.entity_id, sensor.unique_id
    with patch.object(H3PVSensor, "schedule_update_ha_state"):
        for version, address, value in [(0x192, 31001, 0.3), (0x197, 39071, 0.2), (0x192, 31001, 0.3)]:
            registers[30018] = version
            sensor.update_callback({30018})
            assert sensor.native_value is None
            assert sensor.addresses == [address]
            sensor.update_callback({address})
            assert sensor.native_value == pytest.approx(value)
            assert identity == (sensor.entity_id, sensor.unique_id)
    controller.write_register.assert_not_called()
    controller.write_registers.assert_not_called()


def test_excluded_profiles() -> None:
    assert sensors(controller_for({30018: 407}, "AC3"))["pv1_power"].addresses == [31002]
    assert sensors(controller_for({30018: 407}), Inv.H3_PRE180)["pv1_power"].addresses == [31002]


async def test_first_poll_without_version_entity(hass: HomeAssistant) -> None:
    details = {
        "inverter_base": "H3",
        "inverter_conn": "AUX",
        "inverter_model": "H3-8.0-E",
        "friendly_name": "second",
        "entity_id_prefix": "second",
        "unique_id_prefix": "second",
    }
    words = {30018: 407, 31002: 0, 39279: 0, 39280: 108}
    client = MagicMock()
    client.read_registers = AsyncMock(
        side_effect=lambda start, count, *_args: [words.get(start + i, 0) for i in range(count)]
    )
    controller = ModbusController(
        hass, client, inverter_connection_type_profile_from_config(details), details, 247, 10, 30
    )
    sensor = sensors(controller)["pv1_power"]
    try:
        with patch.object(sensor, "schedule_update_ha_state"):
            controller.register_modbus_entity(sensor)
            await controller._refresh(dt_util.utcnow())  # noqa: SLF001
            assert sensor.addresses == [39280, 39279]
            await controller._refresh(dt_util.utcnow())  # noqa: SLF001
            assert sensor.native_value == pytest.approx(0.108)
    finally:
        controller.unload()
