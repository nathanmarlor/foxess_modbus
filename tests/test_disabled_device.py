"""Pausing one inverter should leave its peers running (#1049)."""

from typing import Any
from unittest.mock import AsyncMock
from unittest.mock import MagicMock

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry  # type: ignore[import-untyped]

from custom_components.foxess_modbus.inverter_profiles import inverter_connection_type_profile_from_config
from custom_components.foxess_modbus.modbus_controller import ModbusController


def _controller(hass: HomeAssistant, client: MagicMock, name: str, entry_id: str) -> ModbusController:
    details = {
        "inverter_base": "H3",
        "inverter_conn": "AUX",
        "inverter_model": "H3-10.0-E",
        "friendly_name": name,
        "_device_key": "inverter:" + name,
        "entity_id_prefix": name,
        "unique_id_prefix": name,
    }
    client.read_registers = AsyncMock(side_effect=lambda _start, count, *_args: [0] * count)
    client.write_registers = AsyncMock()
    return ModbusController(
        hass, client, inverter_connection_type_profile_from_config(details), details, 247, 10, 100, entry_id=entry_id
    )


@pytest.mark.parametrize(
    "identifier", [("foxess_modbus", "H3-10.0-E", "AUX", "first"), ("foxess_modbus", "inverter:first")]
)
async def test_pause_one_inverter(hass: HomeAssistant, identifier: Any) -> None:
    entry = MockConfigEntry(domain="foxess_modbus")
    entry.add_to_hass(hass)
    registry = dr.async_get(hass)
    device = registry.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={identifier},
    )
    client, peer = MagicMock(), MagicMock()
    first, second = (
        _controller(hass, client, "first", entry.entry_id),
        _controller(hass, peer, "second", entry.entry_id),
    )
    try:
        registry.async_update_device(device.id, disabled_by=dr.DeviceEntryDisabler.USER)
        await first._refresh(dt_util.utcnow())  # noqa: SLF001
        await second._refresh(dt_util.utcnow())  # noqa: SLF001
        client.read_registers.assert_not_called()
        client.write_registers.assert_not_called()
        assert peer.read_registers.await_count > 0
        registry.async_update_device(device.id, disabled_by=None)
        await first._refresh(dt_util.utcnow())  # noqa: SLF001
        assert client.read_registers.await_count > 0
    finally:
        first.unload()
        second.unload()
