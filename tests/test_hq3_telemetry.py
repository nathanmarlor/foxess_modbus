from datetime import UTC
from datetime import datetime
from unittest.mock import AsyncMock
from unittest.mock import call

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry  # type: ignore[import-untyped]

from custom_components.foxess_modbus.client.modbus_client import ModbusClient
from custom_components.foxess_modbus.common.types import ConnectionType
from custom_components.foxess_modbus.common.types import InverterModel
from custom_components.foxess_modbus.common.types import RegisterType
from custom_components.foxess_modbus.const import ADAPTER_ID
from custom_components.foxess_modbus.const import DOMAIN
from custom_components.foxess_modbus.const import ENTITY_ID_PREFIX
from custom_components.foxess_modbus.const import FRIENDLY_NAME
from custom_components.foxess_modbus.const import HOST
from custom_components.foxess_modbus.const import INVERTER_BASE
from custom_components.foxess_modbus.const import INVERTER_CONN
from custom_components.foxess_modbus.const import INVERTER_MODEL
from custom_components.foxess_modbus.const import INVERTERS
from custom_components.foxess_modbus.const import MODBUS_SLAVE
from custom_components.foxess_modbus.const import MODBUS_TYPE
from custom_components.foxess_modbus.const import TCP
from custom_components.foxess_modbus.const import UNIQUE_ID_PREFIX


@pytest.fixture
def hq3_entry(hass: HomeAssistant) -> MockConfigEntry:
    inverter = {
        ADAPTER_ID: "direct",
        HOST: "inverter.example:502",
        INVERTER_BASE: InverterModel.HQ3,
        INVERTER_MODEL: "HQ3-15.0-M",
        INVERTER_CONN: ConnectionType.LAN,
        MODBUS_SLAVE: 247,
        MODBUS_TYPE: TCP,
        FRIENDLY_NAME: "",
        ENTITY_ID_PREFIX: "",
        UNIQUE_ID_PREFIX: "",
    }
    entry = MockConfigEntry(domain=DOMAIN, version=7, data={INVERTERS: {"inverter": inverter}})
    entry.add_to_hass(hass)
    return entry


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.parametrize(
    ("grid_words", "grid_consumption", "feed_in", "battery_words", "battery_power"),
    [
        ([0xFFFF, 40986], 2.455, 0.0, [0xFFFF, 64286], -1.25),
        ([0, 18420], 0.0, 1.842, [0, 2500], 2.5),
    ],
)
async def test_hq3_decodes_telemetry_in_home_assistant(
    hass: HomeAssistant,
    hq3_entry: MockConfigEntry,
    monkeypatch: pytest.MonkeyPatch,
    grid_words: list[int],
    grid_consumption: float,
    feed_in: float,
    battery_words: list[int],
    battery_power: float,
) -> None:
    blocks = {
        (37002, 1): [1],
        (37611, 2): [243, 63],
        (37624, 1): [97],
        (38814, 2): grid_words,
        (39219, 8): [0, 127, 0, 370, 0, 1834, 0, 2331],
        (39237, 2): battery_words,
        (39279, 4): [0, 2130, 0, 1480],
        (39601, 2): [2, 3456],
        (39605, 8): [1, 5678, 0, 123, 1, 2345, 0, 276],
        (39617, 8): [1, 2445, 0, 786, 1, 464, 0, 234],
        (39629, 2): [3, 4567],
    }

    async def read_registers(address: int, count: int, register_type: RegisterType, slave: int) -> list[int]:
        assert register_type == RegisterType.HOLDING
        assert slave == 247
        return blocks[address, count]

    read_mock = AsyncMock(side_effect=read_registers)
    monkeypatch.setattr(ModbusClient, "read_registers", read_mock)
    monkeypatch.setattr(ModbusClient, "close", AsyncMock())

    assert await hass.config_entries.async_setup(hq3_entry.entry_id)
    await hass.async_block_till_done()

    try:
        controller = hass.data[DOMAIN][hq3_entry.entry_id]["controllers"][0]
        await controller._refresh(datetime.now(UTC))  # noqa: SLF001
        await hass.async_block_till_done()

        assert read_mock.await_args_list == [
            call(address, count, RegisterType.HOLDING, 247) for address, count in blocks
        ]
        expected = {
            "battery_soc_1": 63,
            "battery_soh_1": 97,
            "battery_temp_1": 24.3,
            "grid_ct": feed_in - grid_consumption,
            "grid_consumption": grid_consumption,
            "feed_in": feed_in,
            "pv1_power": 2.13,
            "pv2_power": 1.48,
            "load_power_R": 0.127,
            "load_power_S": 0.370,
            "load_power_T": 1.834,
            "load_power": 2.331,
            "invbatpower": battery_power,
            "battery_charge": max(-battery_power, 0),
            "battery_discharge": max(battery_power, 0),
            "battery_charge_today": 1.23,
            "battery_charge_total": 712.14,
            "battery_discharge_today": 2.76,
            "battery_discharge_total": 678.81,
            "grid_consumption_energy_total": 679.81,
            "grid_consumption_energy_today": 7.86,
            "total_yield_total": 660.0,
            "total_yield_today": 2.34,
            "solar_energy_total": 1345.28,
            "load_power_total": 2011.75,
        }
        for key, value in expected.items():
            state = hass.states.get(f"sensor.{key}")
            assert state is not None, key
            assert float(state.state) == pytest.approx(value), key
        assert hass.states.get("sensor.pv_power_now") is None
    finally:
        assert await hass.config_entries.async_unload(hq3_entry.entry_id)


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_hq3_optional_grid_sensors_after_enable_and_reload(
    hass: HomeAssistant, hq3_entry: MockConfigEntry, monkeypatch: pytest.MonkeyPatch
) -> None:
    grid_blocks = {
        (39123, 3): [2298, 2321, 2374],
        (39139, 1): [4992],
    }

    async def read_registers(address: int, count: int, register_type: RegisterType, slave: int) -> list[int]:
        assert register_type == RegisterType.HOLDING
        assert slave == 247
        return grid_blocks.get((address, count), [0] * count)

    read_mock = AsyncMock(side_effect=read_registers)
    monkeypatch.setattr(ModbusClient, "read_registers", read_mock)
    monkeypatch.setattr(ModbusClient, "close", AsyncMock())

    assert await hass.config_entries.async_setup(hq3_entry.entry_id)
    await hass.async_block_till_done()

    try:
        registry = er.async_get(hass)
        expected = {"rfreq": 49.92, "grid_voltage_R": 229.8, "grid_voltage_S": 232.1, "grid_voltage_T": 237.4}
        enabled_sensors = {}
        for key, value in expected.items():
            entity_id = registry.async_get_entity_id("sensor", DOMAIN, f"{DOMAIN}_{key}")
            assert entity_id is not None, key
            entity = registry.async_get(entity_id)
            assert entity is not None
            assert entity.disabled_by == er.RegistryEntryDisabler.INTEGRATION
            assert hass.states.get(entity_id) is None
            registry.async_update_entity(entity_id, disabled_by=None)
            enabled_sensors[entity_id] = value
        await hass.async_block_till_done()

        assert await hass.config_entries.async_reload(hq3_entry.entry_id)
        await hass.async_block_till_done()
        controller = hass.data[DOMAIN][hq3_entry.entry_id]["controllers"][0]
        await controller._refresh(datetime.now(UTC))  # noqa: SLF001
        await hass.async_block_till_done()

        read_mock.assert_has_awaits([call(address, count, RegisterType.HOLDING, 247) for address, count in grid_blocks])
        for entity_id, value in enabled_sensors.items():
            state = hass.states.get(entity_id)
            assert state is not None, entity_id
            assert float(state.state) == pytest.approx(value), entity_id
    finally:
        assert await hass.config_entries.async_unload(hq3_entry.entry_id)
