from typing import Any
from unittest.mock import MagicMock

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry  # type: ignore[import-untyped]

from custom_components.foxess_modbus.const import DOMAIN
from custom_components.foxess_modbus.identity import device_key
from custom_components.foxess_modbus.identity import legacy_key
from custom_components.foxess_modbus.identity import migrate_devices
from custom_components.foxess_modbus.services.utils import get_controller_from_friendly_name_or_device_id


def details(name: str) -> dict[str, Any]:
    return {"inverter_model": "H3-10.0-E", "inverter_conn": "AUX", "friendly_name": name}


async def test_migrate_device_and_keep_target(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    registry = dr.async_get(hass)
    roof = details("Roof")
    legacy: Any = legacy_key(roof)
    other = ("external", "keep")
    device = registry.async_get_or_create(config_entry_id=entry.entry_id, identifiers={legacy, other})
    registry.async_update_device(device.id, name_by_user="East")
    entities = er.async_get(hass)
    sensor = entities.async_get_or_create("sensor", DOMAIN, "roof_pv", device_id=device.id, config_entry=entry)
    for _ in range(2):
        migrate_devices(hass, entry.entry_id, {"a": roof})
    updated = registry.async_get(device.id)
    assert updated and updated.name_by_user == "East"
    assert updated.identifiers == {(DOMAIN, device_key(entry.entry_id, roof)), other}
    assert entities.async_get(sensor.entity_id) == sensor
    controller = MagicMock(inverter_details=roof)
    assert get_controller_from_friendly_name_or_device_id(device.id, [controller], hass) is controller
    with pytest.raises(HomeAssistantError, match="unavailable"):
        get_controller_from_friendly_name_or_device_id(device.id, [MagicMock(inverter_details=details("Roof"))], hass)


async def test_conflict_prevents_partial_migration(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    registry = dr.async_get(hass)
    first, second = details("Roof"), details("Garage")
    for item in (first, second):
        old: Any = legacy_key(item)
        registry.async_get_or_create(config_entry_id=entry.entry_id, identifiers={old})
    registry.async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(DOMAIN, device_key(entry.entry_id, second))}
    )
    before = dr.async_entries_for_config_entry(registry, entry.entry_id)
    with pytest.raises(HomeAssistantError, match="Conflicting"):
        migrate_devices(hass, entry.entry_id, {"a": first, "b": second})
    assert before == dr.async_entries_for_config_entry(registry, entry.entry_id)
