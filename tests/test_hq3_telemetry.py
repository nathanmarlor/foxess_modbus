from datetime import UTC
from datetime import datetime
from unittest.mock import AsyncMock
from unittest.mock import call

import pytest
from homeassistant.core import HomeAssistant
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


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.parametrize(
    ("grid_words", "grid_consumption", "feed_in"),
    [([0xFFFF, 40986], 2.455, 0.0), ([0, 18420], 0.0, 1.842)],
)
async def test_hq3_decodes_telemetry_in_home_assistant(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch, grid_words: list[int], grid_consumption: float, feed_in: float
) -> None:
    blocks = {
        (37002, 1): [1],
        (37611, 2): [243, 63],
        (37624, 1): [97],
        (38814, 2): grid_words,
        (39219, 8): [0, 127, 0, 370, 0, 1834, 0, 2331],
        (39607, 2): [0, 123],
        (39611, 2): [0, 276],
        (39617, 8): [1, 2445, 0, 786, 1, 464, 0, 234],
    }

    async def read_registers(address: int, count: int, register_type: RegisterType, slave: int) -> list[int]:
        assert register_type == RegisterType.HOLDING
        assert slave == 247
        return blocks[address, count]

    read_mock = AsyncMock(side_effect=read_registers)
    monkeypatch.setattr(ModbusClient, "read_registers", read_mock)
    monkeypatch.setattr(ModbusClient, "close", AsyncMock())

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
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    try:
        controller = hass.data[DOMAIN][entry.entry_id]["controllers"][0]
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
            "load_power_R": 0.127,
            "load_power_S": 0.370,
            "load_power_T": 1.834,
            "load_power": 2.331,
            "battery_charge_today": 1.23,
            "battery_discharge_today": 2.76,
            "grid_consumption_energy_total": 679.81,
            "grid_consumption_energy_today": 7.86,
            "total_yield_total": 660.0,
            "total_yield_today": 2.34,
        }
        for key, value in expected.items():
            state = hass.states.get(f"sensor.{key}")
            assert state is not None, key
            assert float(state.state) == pytest.approx(value), key
    finally:
        assert await hass.config_entries.async_unload(entry.entry_id)
