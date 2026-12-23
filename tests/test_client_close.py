import asyncio
from unittest.mock import MagicMock

import pytest
from homeassistant.core import HomeAssistant

from custom_components.foxess_modbus.client.modbus_client import ModbusClient
from custom_components.foxess_modbus.common.types import RegisterType
from custom_components.foxess_modbus.inverter_adapters import ADAPTERS


async def test_close_rejects_queued_and_late_io(hass: HomeAssistant) -> None:
    client = ModbusClient(hass, "tcp", ADAPTERS["elfin_ew11"], {"host": "192.0.2.1", "port": 502})
    transport = MagicMock(connected=False)
    client._client = transport  # noqa: SLF001
    async with client._lock:  # noqa: SLF001
        read = asyncio.create_task(client.read_registers(30018, 1, RegisterType.HOLDING, 247))
        write = asyncio.create_task(client.write_registers(41009, [10], 247))
        closing = asyncio.create_task(client.close())
        await asyncio.sleep(0)
    await closing
    for task in (read, write):
        with pytest.raises(RuntimeError, match="unloaded"):
            await task
    with pytest.raises(RuntimeError, match="unloaded"):
        await client.write_registers(41009, [10, 20], 247)
    transport.close.assert_called_once()
    transport.connect.assert_not_called()
    transport.read_holding_registers.assert_not_called()
    transport.write_register.assert_not_called()
    transport.write_registers.assert_not_called()
