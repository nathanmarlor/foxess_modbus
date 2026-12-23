from unittest.mock import AsyncMock
from unittest.mock import MagicMock

from custom_components.foxess_modbus import async_reload_entry
from custom_components.foxess_modbus import async_unload_entry
from custom_components.foxess_modbus.const import DOMAIN
from custom_components.foxess_modbus.const import PLATFORMS


async def test_reload_uses_entry_lock() -> None:
    hass = MagicMock()
    hass.config_entries.async_reload = AsyncMock()
    entry = MagicMock(entry_id="roof")
    await async_reload_entry(hass, entry)
    hass.config_entries.async_reload.assert_awaited_once_with("roof")


async def test_failed_unload_keeps_controller_and_listener() -> None:
    hass = MagicMock()
    entry = MagicMock(entry_id="roof")
    controller = MagicMock()
    client = MagicMock(close=AsyncMock())
    remove = MagicMock()
    data = {"controllers": [controller], "modbus_clients": [client], "unload": remove}
    hass.data = {DOMAIN: {"roof": data}}
    hass.config_entries.async_unload_platforms = AsyncMock(side_effect=[False, True])
    assert not await async_unload_entry(hass, entry)
    hass.config_entries.async_unload_platforms.assert_awaited_once_with(entry, PLATFORMS)
    controller.unload.assert_not_called()
    client.close.assert_not_called()
    remove.assert_not_called()
    assert hass.data[DOMAIN]["roof"] is data
    assert await async_unload_entry(hass, entry)
    controller.unload.assert_called_once()
    client.close.assert_awaited_once()
    remove.assert_called_once()
    assert "roof" not in hass.data[DOMAIN]
