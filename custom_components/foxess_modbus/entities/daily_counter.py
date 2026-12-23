"""Local calendar rules for register-backed daily energy counters."""

from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import RestoreSensor
from homeassistant.components.sensor import SensorExtraStoredData
from homeassistant.helpers.entity import Entity
from homeassistant.util import dt as dt_util

from ..common.entity_controller import EntityController
from ..common.types import Inv
from ..common.types import RegisterType
from ..const import ROUND_SENSOR_VALUES
from .entity_factory import ENTITY_DESCRIPTION_KWARGS
from .modbus_sensor import ModbusSensor
from .modbus_sensor import ModbusSensorDescription


@dataclass
class DailyCounterData(SensorExtraStoredData):
    day: str

    def as_dict(self) -> dict[str, Any]:
        return {**super().as_dict(), "day": self.day}


def suppress_daily_sample(value: float, day: str, previous: float | None, previous_day: str) -> bool:
    """Keep yesterday's unchanged positive value pending until the first distinct reading."""
    if previous is None or previous <= 0 or not previous_day:
        return False
    if day == previous_day:
        return value == 0
    return value == previous


@dataclass(kw_only=True, **ENTITY_DESCRIPTION_KWARGS)
class DailyEnergyDescription(ModbusSensorDescription):  # type: ignore[misc]
    def create_entity_if_supported(
        self, controller: EntityController, inverter_model: Inv, register_type: RegisterType
    ) -> Entity | None:
        addresses = self._addresses_for_inverter_model(self.addresses, inverter_model, register_type)
        if addresses is None:
            return None
        rounding = self.round_to if controller.inverter_details.get(ROUND_SENSOR_VALUES) else None
        return DailyEnergySensor(controller, self, addresses, rounding)


class DailyEnergySensor(ModbusSensor, RestoreSensor):
    """Preserve the accepted local date through missing values and restarts."""

    _day = ""
    _reference: float | None = None

    def update_callback(self, changed_addresses: set[int]) -> None:
        # The local date can change even if the inverter still reports yesterday's reading.
        if self._day and self._day != dt_util.now().date().isoformat():
            self._address_updated()
        else:
            super().update_callback(changed_addresses)

    async def async_added_to_hass(self) -> None:
        previous = await self.async_get_last_extra_data()
        if previous is not None:
            state = previous.as_dict()
            value = state.get("native_value")
            if state.get("native_unit_of_measurement") == self.native_unit_of_measurement and isinstance(
                value, (int, float)
            ):
                self._day = state.get("day", "")
                self._reference = value
        await super().async_added_to_hass()

    @property
    def extra_restore_state_data(self) -> DailyCounterData:
        return DailyCounterData(self._reference, self.native_unit_of_measurement, self._day)

    def _calculate_native_value(self) -> int | float | None:
        value = super()._calculate_native_value()
        if value is None:
            return None
        day = dt_util.now().date().isoformat()
        if suppress_daily_sample(value, day, self._reference, self._day):
            return None
        self._day, self._reference = day, value
        return value
