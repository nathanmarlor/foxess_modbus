"""Read-only totals from two explicitly paired H3 inverters."""

import re
from asyncio import TimerHandle
from collections.abc import Mapping
from datetime import date
from math import fsum
from math import isfinite
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.components.sensor import SensorEntity
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.util import dt as dt_util

from ..common.entity_controller import EntityController
from ..common.entity_controller import ModbusControllerEntity
from ..common.types import InverterModel
from ..const import DOMAIN
from ..const import HOST
from ..const import INVERTER_BASE
from ..const import MODBUS_SLAVE
from ..const import POLL_RATE
from .modbus_sensor import ModbusSensor

# Only independent measurements. Never sum grid, household or other shared meter readings.
_POWER = {
    "pv_power": "Solar power (preview)",
    "inverter_power": "Inverter AC power (preview)",
    "battery_charge": "Battery charging power",
    "battery_discharge": "Battery discharging power",
}
_ENERGY = {
    "solar_energy": "Solar energy",
    "total_yield": "Total yield",
    "battery_charge": "Battery charge",
    "battery_discharge": "Battery discharge",
}
_METRICS = {
    **_POWER,
    **{f"{key}_{period}": f"{label} {period}" for key, label in _ENERGY.items() for period in ("today", "total")},
    "battery_soc": "Battery state of charge",
    "battery_energy": "Estimated stored energy",
    "battery_capacity": "Configured battery capacity",
}


class _Sample(ModbusControllerEntity):
    """Observe complete polls without requesting extra registers."""

    def __init__(
        self, owner: "SiteSensor", controller: EntityController, inputs: list[ModbusSensor], capacity: float
    ) -> None:
        self.owner = owner
        self.controller = controller
        self.inputs = inputs
        self.capacity = capacity
        self.day: date | None = None
        self.timer: TimerHandle | None = None
        self.closed = False

    @property
    def addresses(self) -> list[int]:
        return []

    def update_callback(self, changed_addresses: set[int]) -> None:
        # PV addresses can change after the manager version is read.
        if all(sensor.addresses and set(sensor.addresses) <= changed_addresses for sensor in self.inputs):
            self.owner.hass.loop.call_soon(self._sample)

    def _sample(self) -> None:
        if self.closed or not self.controller.is_connected:
            return
        if self.timer:
            self.timer.cancel()
        self.timer = self.owner.hass.loop.call_later(3 * self.controller.inverter_details[POLL_RATE], self._expire)
        self.day = dt_util.now().date()
        self.owner.refresh()

    def _expire(self) -> None:
        self.day = None
        self.owner.refresh()

    def is_connected_changed_callback(self) -> None:
        if not self.controller.is_connected:
            self._expire()

    def close(self) -> None:
        self.closed = True
        if self.timer:
            self.timer.cancel()
        self.controller.remove_modbus_entity(self)


class SiteSensor(SensorEntity):
    """Publish only complete measurements, independent of HA display units."""

    _attr_should_poll = False
    _attr_has_entity_name = True

    def __init__(
        self, entry_id: str, key: str, inputs: list[tuple[EntityController, list[ModbusSensor], float]]
    ) -> None:
        self.key = key
        self._attr_name = _METRICS[key]
        self._attr_unique_id = f"site:{entry_id}:{key}"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, f"site:{entry_id}")}, name="FoxESS Parallel System")
        self._attr_native_unit_of_measurement = "kW" if key in _POWER else "%" if key == "battery_soc" else "kWh"
        self._attr_device_class = {
            "kW": SensorDeviceClass.POWER,
            "%": SensorDeviceClass.BATTERY,
            "kWh": SensorDeviceClass.ENERGY,
        }[self._attr_native_unit_of_measurement]
        self._attr_suggested_display_precision = 1 if key == "battery_soc" else 3
        self.capacity = fsum(capacity for _, _, capacity in inputs)
        self.samples = [_Sample(self, *item) for item in inputs if item[1]]
        self._attr_available = not self.samples
        self._attr_native_value = self.capacity if not self.samples else None

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        for sample in self.samples:
            sample.controller.register_modbus_entity(sample)
            self.async_on_remove(sample.close)

    def refresh(self) -> None:
        self._attr_native_value = self._total()
        self._attr_available = self._attr_native_value is not None
        self.async_write_ha_state()

    def _total(self) -> float | None:
        values = []
        weighted = self.key in ("battery_soc", "battery_energy")
        for sample in self.samples:
            if sample.day is None or not sample.controller.is_connected:
                return None
            if self.key.endswith("_today") and sample.day != dt_util.now().date():
                return None
            for source in sample.inputs:
                value = source.native_value
                if not source.available or not isinstance(value, (int, float)) or not isfinite(value):
                    return None
                if weighted and not 0 <= value <= 100:
                    return None
                values.append(value * sample.capacity if weighted else value)
        if weighted:
            return fsum(values) / (self.capacity if self.key == "battery_soc" else 100)
        return fsum(values)


def _keys(key: str, sensors: Mapping[str, ModbusSensor]) -> list[str]:
    if key == "pv_power":
        return [k for k in sensors if re.fullmatch(r"pv[1-9][0-9]*_power", k)]
    if key == "inverter_power":
        return ["inv_power_R", "inv_power_S", "inv_power_T"]
    if key == "battery_capacity":
        return []
    return ["battery_soc" if key == "battery_energy" else key]


def site_sensors(
    entry_id: str,
    options: Mapping[str, Any],
    members: Mapping[str, tuple[EntityController, Mapping[str, ModbusSensor]]],
) -> list[SiteSensor]:
    """Ignore stale options after a membership change."""
    capacities = options.get("capacities", {})
    if len(members) != 2 or options.get("master") not in members or set(capacities) != set(members):
        return []
    endpoints = set()
    for identifier, (controller, _) in members.items():
        details = controller.inverter_details
        if details[INVERTER_BASE] not in {InverterModel.H3, InverterModel.H3_SMART, InverterModel.H3_PRO}:
            return []
        capacity = capacities[identifier]
        if isinstance(capacity, bool) or not isinstance(capacity, (int, float)) or not 0 <= capacity <= 1000:
            return []
        endpoints.add((details[HOST], details[MODBUS_SLAVE]))
    if len(endpoints) != 2:
        return []
    result = []
    for key in _METRICS:
        inputs = []
        for identifier, (controller, sensors) in members.items():
            capacity = capacities[identifier]
            if key.startswith("battery_") and not capacity:
                continue
            keys = _keys(key, sensors)
            if (not keys and key != "battery_capacity") or not set(keys) <= sensors.keys():
                break
            inputs.append((controller, [sensors[k] for k in keys], capacity))
        else:
            if inputs:
                result.append(SiteSensor(entry_id, key, inputs))
    return result
