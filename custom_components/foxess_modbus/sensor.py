"""Sensor platform for foxess_modbus."""

import logging

from homeassistant.components.sensor import SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .common.types import HassData
from .const import DOMAIN
from .const import INVERTERS
from .entities.connection_status_sensor import ConnectionStatusSensor
from .entities.modbus_sensor import ModbusSensor
from .entities.site_sensor import site_sensors
from .inverter_profiles import create_entities

_LOGGER = logging.getLogger(__package__)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_devices: AddEntitiesCallback) -> None:
    """Setup sensor platform."""

    hass_data: HassData = hass.data[DOMAIN]
    controllers = hass_data[entry.entry_id]["controllers"]

    site = entry.options.get("parallel_site")
    members = {}
    for identifier, controller in zip(entry.data[INVERTERS], controllers, strict=True):
        async_add_devices([ConnectionStatusSensor(controller)])
        # We have to add sensors which don't depend on other sensors, before we add the sensors which *do* depend on
        # other sensors (like the integration sensors), otherwise HA crashes when trying to create the IntegrationSensor
        # because it can't find the sensor it depends on. See https://github.com/nathanmarlor/foxess_modbus/issues/886
        direct = create_entities(SensorEntity, controller, filter_depends_on_other_entites=False)
        if site:
            registry = er.async_get(hass)
            inputs = {}
            for sensor in direct:
                if isinstance(sensor, ModbusSensor):
                    key = sensor.entity_description.key
                    if key.startswith("pv") and key.endswith("_power"):
                        entity_id = registry.async_get_entity_id("sensor", DOMAIN, sensor.unique_id)
                        row = registry.async_get(entity_id) if entity_id else None
                        if row and row.disabled_by is er.RegistryEntryDisabler.USER:
                            continue
                    inputs[key] = sensor
            members[identifier] = (controller, inputs)
        async_add_devices(direct)
        async_add_devices(create_entities(SensorEntity, controller, filter_depends_on_other_entites=True))
    if site:
        async_add_devices(site_sensors(entry.entry_id, site, members))
