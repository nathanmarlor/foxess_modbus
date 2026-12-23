"""Preserve registered devices when upgrading from legacy four-part keys."""

import hashlib
import json
from collections.abc import Mapping
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr

from .const import DOMAIN
from .const import FRIENDLY_NAME
from .const import INVERTER_CONN
from .const import INVERTER_MODEL

DEVICE_KEY = "_device_key"


def device_key(entry_id: str, details: Mapping[str, Any]) -> str:
    """Keep the original identity across remove/keep/re-add, which generates a fresh inverter UUID."""
    encoded = json.dumps(legacy_key(details), separators=(",", ":")).encode()
    return f"inverter:{entry_id}:{hashlib.sha256(encoded).hexdigest()}"


def legacy_key(details: Mapping[str, Any]) -> tuple[str, ...]:
    return (DOMAIN, details[INVERTER_MODEL], details[INVERTER_CONN], details[FRIENDLY_NAME])


def migrate_devices(hass: HomeAssistant, entry_id: str, inverters: Mapping[str, dict[str, Any]]) -> None:
    """Preflight all matches before updating any device. Never merge ambiguous records."""
    registry = dr.async_get(hass)
    devices = dr.async_entries_for_config_entry(registry, entry_id)
    updates: dict[str, set[tuple[str, str]]] = {}
    seen: set[tuple[str, ...]] = set()
    for details in inverters.values():
        key = device_key(entry_id, details)
        details[DEVICE_KEY] = key
        legacy = legacy_key(details)
        if legacy in seen:
            raise HomeAssistantError("Duplicate inverter identity")
        seen.add(legacy)
        modern = (DOMAIN, key)
        matches = [
            device for device in devices if any(tuple(item) == legacy or item == modern for item in device.identifiers)
        ]
        if len(matches) > 1:
            raise HomeAssistantError("Conflicting inverter devices. Registry migration cancelled.")
        for device in matches:
            if any(tuple(item) == legacy for item in device.identifiers):
                if device.id in updates or any(
                    i[0] == DOMAIN and tuple(i) != legacy and i != modern for i in device.identifiers
                ):
                    raise HomeAssistantError("Ambiguous inverter identifiers. Registry migration cancelled.")
                updates[device.id] = {i for i in device.identifiers if tuple(i) != legacy} | {modern}
    for device_id, identifiers in updates.items():
        registry.async_update_device(device_id, new_identifiers=identifiers)
