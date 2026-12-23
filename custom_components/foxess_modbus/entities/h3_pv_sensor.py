"""Select the H3 Classic PV register map from the connected manager, per inverter."""

from dataclasses import dataclass
from dataclasses import replace

from homeassistant.helpers.entity import Entity

from ..common.entity_controller import EntityController
from ..common.types import Inv
from ..common.types import InverterModel
from ..common.types import RegisterType
from ..const import INVERTER_BASE
from ..const import ROUND_SENSOR_VALUES
from .entity_factory import ENTITY_DESCRIPTION_KWARGS
from .modbus_sensor import ModbusSensor
from .modbus_sensor import ModbusSensorDescription

_MANAGER = 30018
# Controller reads least significant word first. The inverter stores high words first.
H3_193 = {
    "pv1_voltage": [39070],
    "pv1_current": [39071],
    "pv1_power": [39280, 39279],
    "pv2_voltage": [39072],
    "pv2_current": [39073],
    "pv2_power": [39282, 39281],
}


def uses_new_pv_map(version: int | None) -> bool:
    """Manager 1.97 is encoded as 0x0197, not decimal 197."""
    return isinstance(version, int) and 0x0193 <= version <= 0x9999 and f"{version:x}".isdigit()


@dataclass(kw_only=True, **ENTITY_DESCRIPTION_KWARGS)
class PVDescription(ModbusSensorDescription):  # type: ignore[misc]
    def create_entity_if_supported(
        self, controller: EntityController, inverter_model: Inv, register_type: RegisterType
    ) -> Entity | None:
        if (
            inverter_model == Inv.H3_180
            and register_type == RegisterType.HOLDING
            and controller.inverter_details.get(INVERTER_BASE) == InverterModel.H3
            and self.key in H3_193
        ):
            legacy = self._addresses_for_inverter_model(self.addresses, inverter_model, register_type)
            if legacy is not None:
                return H3PVSensor(controller, self, legacy)
        return super().create_entity_if_supported(controller, inverter_model, register_type)


class H3PVSensor(ModbusSensor):
    """Retain the original identity and reset cached measurements when firmware changes."""

    def __init__(self, controller: EntityController, description: ModbusSensorDescription, legacy: list[int]) -> None:
        self._legacy = legacy
        self._original = description
        self._modern = uses_new_pv_map(controller.read(_MANAGER, signed=False))
        rounding = description.round_to if controller.inverter_details.get(ROUND_SENSOR_VALUES) else None
        super().__init__(controller, self._description(), H3_193[description.key] if self._modern else legacy, rounding)

    def _description(self) -> ModbusSensorDescription:
        if self._modern and self._original.key.endswith("_current"):
            return replace(self._original, scale=0.01)
        return self._original

    def update_callback(self, changed_addresses: set[int]) -> None:
        if _MANAGER in changed_addresses:
            modern = uses_new_pv_map(self._controller.read(_MANAGER, signed=False))
            if modern != self._modern:
                self._controller.remove_modbus_entity(self)
                self._modern = modern
                self.entity_description = self._description()
                self._addresses = H3_193[self._original.key] if modern else self._legacy
                self._controller.register_modbus_entity(self)
                self._attr_native_value = None
                if self._moving_average_filter is not None:
                    self._moving_average_filter.clear()
                self.schedule_update_ha_state()
                return
        super().update_callback(changed_addresses)
