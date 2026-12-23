"""Utilities used by services"""

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry

from ..const import DOMAIN
from ..const import FRIENDLY_NAME
from ..identity import DEVICE_KEY
from ..modbus_controller import ModbusController


def get_controller_from_friendly_name_or_device_id(
    device_id: str | None,
    controllers: list[ModbusController],
    hass: HomeAssistant,
) -> ModbusController:
    # HomeAssisantErrors here are shown to the user when they call a service or use the charge period card

    if len(controllers) == 0:
        raise HomeAssistantError("No inverters configured in FoxESS - Modbus")

    """Fetch a ModbusController from a string containing either its device ID or friendly name"""
    if device_id is None:
        device_id = ""

    # See if there's a device with this ID first
    registry = device_registry.async_get(hass)
    device = registry.async_get(device_id)
    if device is not None:
        identifiers = [
            tuple(str(part) for part in item)
            for item in device.identifiers
            if item[0] == DOMAIN and (len(item) == 4 or (len(item) == 2 and item[1].startswith("inverter:")))
        ]
        if len(identifiers) != 1:
            raise HomeAssistantError(
                f"Device with ID '{device_id}' is not an inverter from the foxess_modbus integration"
            )
        if len(identifiers[0]) == 2:
            targets = [c for c in controllers if c.inverter_details.get(DEVICE_KEY) == identifiers[0][1]]
            if len(targets) != 1:
                raise HomeAssistantError("Inverter device is unavailable or ambiguous")
            return targets[0]
        friendly_name = identifiers[0][3]
    else:
        # No? OK, they probably specified a friendly name
        friendly_name = device_id

    modbus_controller = next(
        (controller for controller in controllers if controller.inverter_details[FRIENDLY_NAME] == friendly_name),
        None,
    )

    if modbus_controller is None:
        friendly_names = ", ".join(f"'{controller.inverter_details[FRIENDLY_NAME]}'" for controller in controllers)

        raise HomeAssistantError(
            f"Unable to find an inverter with the device ID or friendly name '{friendly_name}'. Valid friendly names: "
            f"{friendly_names}"
        )

    return modbus_controller
