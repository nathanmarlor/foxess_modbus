"""Home Assistant permissions for raw register actions."""

from typing import Any
from unittest.mock import AsyncMock
from unittest.mock import MagicMock
from unittest.mock import patch

import pytest
from homeassistant.core import Context
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import Unauthorized

from custom_components.foxess_modbus.const import DOMAIN
from custom_components.foxess_modbus.services import read_registers_service
from custom_components.foxess_modbus.services import write_registers_service

READ = {"inverter": "unit", "type": "holding", "start_address": 0, "count": 1}
WRITE = {"friendly_name": "unit", "start_address": 0, "values": "-1, 0,65535"}


@pytest.mark.parametrize("read", [True, False])
async def test_register_permissions(hass: HomeAssistant, read: bool) -> None:
    controller = MagicMock(inverter_details={"friendly_name": "unit"})
    controller.read_registers = AsyncMock(return_value=[407])
    controller.write_registers = AsyncMock()
    read_registers_service.register(hass, [controller])
    write_registers_service.register(hass, [controller])
    action = "read_registers" if read else "write_registers"

    async def invoke(user_id: str | None) -> Any:
        return await hass.services.async_call(
            DOMAIN,
            action,
            dict(READ if read else WRITE),
            blocking=True,
            return_response=read,
            context=Context(user_id=user_id),
        )

    with (
        patch(
            "custom_components.foxess_modbus.services.utils.device_registry.async_get",
            return_value=MagicMock(async_get=MagicMock(return_value=None)),
        ),
        patch.object(hass.auth, "async_get_user", AsyncMock()) as user,
    ):
        user.return_value = MagicMock(is_admin=False)
        with pytest.raises(Unauthorized):
            await invoke("ordinary")
        controller.write_registers.assert_not_called()
        controller.read_registers.assert_not_called()
        user.return_value = MagicMock(is_admin=True)
        for expected_calls, actor in enumerate(("admin", None), 1):
            result = await invoke(actor)
            if read:
                assert result == {"values": {0: 407}}
            else:
                assert controller.write_registers.await_count == expected_calls
