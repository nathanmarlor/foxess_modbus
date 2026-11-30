"""Resolve source entity IDs before and after entity registry registration."""

from typing import cast
from unittest.mock import MagicMock

import pytest
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry

from custom_components.foxess_modbus.common.entity_controller import EntityController
from custom_components.foxess_modbus.const import DOMAIN
from custom_components.foxess_modbus.const import ENTITY_ID_PREFIX
from custom_components.foxess_modbus.const import UNIQUE_ID_PREFIX
from custom_components.foxess_modbus.entities.modbus_entity_mixin import get_entity_id


@pytest.fixture
def controller(hass: HomeAssistant) -> EntityController:
    controller = MagicMock(spec=EntityController)
    controller.hass = hass
    controller.inverter_details = {ENTITY_ID_PREFIX: "solar_inverter", UNIQUE_ID_PREFIX: "device_1"}
    return cast(EntityController, controller)


@pytest.mark.parametrize("platform", [Platform.SENSOR, Platform.BINARY_SENSOR, Platform.NUMBER, Platform.SELECT])
@pytest.mark.parametrize(
    "prefix, object_id",
    [
        ("", "battery_soc"),
        ("solar_inverter", "solar_inverter_battery_soc"),
        ("Solar Inverter", "solar_inverter_battery_soc"),
    ],
)
def test_unregistered_entity_id_includes_platform(
    controller: EntityController, platform: Platform, prefix: str, object_id: str
) -> None:
    controller.inverter_details[ENTITY_ID_PREFIX] = prefix

    assert get_entity_id(controller, platform, "battery_soc") == f"{platform}.{object_id}"


@pytest.mark.parametrize("platform", [Platform.SENSOR, Platform.BINARY_SENSOR, Platform.NUMBER, Platform.SELECT])
def test_registered_entity_keeps_custom_entity_id(
    hass: HomeAssistant, controller: EntityController, platform: Platform
) -> None:
    registry = entity_registry.async_get(hass)
    entry = registry.async_get_or_create(
        platform, DOMAIN, "foxess_modbus_device_1_battery_soc", suggested_object_id="solar_inverter_battery_soc"
    )
    custom_entity_id = f"{platform}.my_battery_soc"
    registry.async_update_entity(entry.entity_id, new_entity_id=custom_entity_id)

    assert get_entity_id(controller, platform, "battery_soc") == custom_entity_id
