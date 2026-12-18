"""Switch"""

import logging
from dataclasses import dataclass
from dataclasses import field
from typing import Any
from typing import cast

from homeassistant.components.switch import SwitchEntity
from homeassistant.components.switch import SwitchEntityDescription
from homeassistant.const import Platform
from homeassistant.helpers.entity import Entity

from ..common.entity_controller import EntityController
from ..common.types import Inv
from ..common.types import RegisterType
from .base_validator import BaseValidator
from .entity_factory import ENTITY_DESCRIPTION_KWARGS
from .entity_factory import EntityFactory
from .inverter_model_spec import ModbusAddressSpec
from .modbus_entity_mixin import ModbusEntityMixin

_LOGGER: logging.Logger = logging.getLogger(__package__)


@dataclass(kw_only=True, **ENTITY_DESCRIPTION_KWARGS)
class ModbusSwitchDescription(SwitchEntityDescription, EntityFactory):  # type: ignore[misc]
    """Custom switch entity description, backed by a single holding register"""

    address: list[ModbusAddressSpec]
    on_value: int = 1
    off_value: int = 0
    validate: list[BaseValidator] = field(default_factory=list)

    @property
    def entity_type(self) -> type[Entity]:
        return SwitchEntity

    def create_entity_if_supported(
        self,
        controller: EntityController,
        inverter_model: Inv,
        register_type: RegisterType,
    ) -> Entity | None:
        address = self._address_for_inverter_model(self.address, inverter_model, register_type)
        return ModbusSwitch(controller, self, address) if address is not None else None

    def serialize(self, inverter_model: Inv, register_type: RegisterType) -> dict[str, Any] | None:
        addresses = self._addresses_for_inverter_model(self.address, inverter_model, register_type)
        if addresses is None:
            return None

        return {
            "type": "switch",
            "key": self.key,
            "name": self.name,
            "addresses": addresses,
            "on_value": self.on_value,
            "off_value": self.off_value,
        }


class ModbusSwitch(ModbusEntityMixin, SwitchEntity):
    """Switch class"""

    def __init__(
        self,
        controller: EntityController,
        entity_description: ModbusSwitchDescription,
        address: int,
    ) -> None:
        self._controller = controller
        self.entity_description = entity_description
        self._address = address
        self._pending_value: bool | None = None
        self.entity_id = self._get_entity_id(Platform.SWITCH)

    @property
    def is_on(self) -> bool | None:
        if self._pending_value is not None:
            return self._pending_value
        entity_description = cast(ModbusSwitchDescription, self.entity_description)
        value = self._controller.read(self._address, signed=False)
        if value is None:
            return None
        if not self._validate(entity_description.validate, value):
            return None
        if value == entity_description.on_value:
            return True
        if value == entity_description.off_value:
            return False
        _LOGGER.warning(
            "Switch value (%s) for address (%s) is neither on (%s) nor off (%s)",
            value,
            self._address,
            entity_description.on_value,
            entity_description.off_value,
        )
        return None

    async def async_turn_on(self, **kwargs: Any) -> None:  # noqa: ARG002
        await self._write(True)

    async def async_turn_off(self, **kwargs: Any) -> None:  # noqa: ARG002
        await self._write(False)

    async def _write(self, on: bool) -> None:
        entity_description = cast(ModbusSwitchDescription, self.entity_description)
        # Show the new state immediately, so a poll during the write doesn't flip the UI back
        self._pending_value = on
        self.async_write_ha_state()
        try:
            value = entity_description.on_value if on else entity_description.off_value
            await self._controller.write_register(self._address, value)
        finally:
            self._pending_value = None

    @property
    def addresses(self) -> list[int]:
        return [self._address]
