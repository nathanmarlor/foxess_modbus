import logging
from datetime import UTC
from datetime import datetime
from typing import Any
from unittest.mock import AsyncMock
from unittest.mock import MagicMock
from unittest.mock import call

import pytest
from homeassistant.core import HomeAssistant

from custom_components.foxess_modbus.common.exceptions import AutoconnectFailedError
from custom_components.foxess_modbus.common.exceptions import UnsupportedInverterError
from custom_components.foxess_modbus.common.types import ConnectionType
from custom_components.foxess_modbus.common.types import InverterModel
from custom_components.foxess_modbus.common.types import RegisterType
from custom_components.foxess_modbus.const import ENTITY_ID_PREFIX
from custom_components.foxess_modbus.const import INVERTER_BASE
from custom_components.foxess_modbus.const import INVERTER_CONN
from custom_components.foxess_modbus.const import INVERTER_MODEL
from custom_components.foxess_modbus.const import MAX_READ
from custom_components.foxess_modbus.inverter_profiles import inverter_connection_type_profile_from_config
from custom_components.foxess_modbus.modbus_controller import ModbusController
from custom_components.foxess_modbus.modbus_controller import _decode_model


def _packed(text: str, length: int) -> list[int]:
    data = text.encode("ascii").ljust(length * 2, b"\0")
    return [(data[i] << 8) | data[i + 1] for i in range(0, length * 2, 2)]


def test_decode_model_packed() -> None:
    assert _decode_model(_packed("H1-5.0-E-G2", 15)) == "H1-5.0-E-G2"


def test_decode_model_one_char_per_register() -> None:
    assert _decode_model([ord(c) for c in " H3-10.0-E"] + [32] * 5) == "H3-10.0-E"


def test_decode_model_unpopulated() -> None:
    assert _decode_model([0xFFFF] * 15) == ""


@pytest.mark.parametrize("packed", [True, False])
async def test_autodetect_hq3(packed: bool) -> None:
    model = "HQ3-15.0-M"
    words = _packed(model, 15) if packed else [ord(c) for c in model.ljust(15)]
    client = MagicMock()
    client.read_registers = AsyncMock(side_effect=[words[:8], words[8:]])
    client.close = AsyncMock()

    assert await ModbusController.autodetect(client, 247, {MAX_READ: 8}) == (InverterModel.HQ3, model)
    assert client.read_registers.await_args_list == [
        call(30000, 8, RegisterType.HOLDING, 247),
        call(30008, 7, RegisterType.HOLDING, 247),
    ]
    client.close.assert_awaited_once()


async def test_hq3_polls_model_block_for_connection_status(hass: HomeAssistant) -> None:
    model = "HQ3-15.0-M"
    details = {
        ENTITY_ID_PREFIX: "",
        INVERTER_BASE: InverterModel.HQ3,
        INVERTER_CONN: ConnectionType.LAN,
        INVERTER_MODEL: model,
    }
    client = MagicMock()
    client.read_registers = AsyncMock(return_value=_packed(model, 15))
    profile = inverter_connection_type_profile_from_config(details)
    controller = ModbusController(hass, client, profile, details, 247, 10, 100)
    try:
        await controller._refresh(datetime.now(UTC))  # noqa: SLF001
        client.read_registers.assert_awaited_once_with(30000, 15, RegisterType.HOLDING, 247)
        assert controller.is_connected
        assert controller.current_connection_error is None
    finally:
        controller.unload()


async def test_autodetect_falls_back_to_sunspec() -> None:
    # Register contents taken from a WEG SIW200H S114 W20 (FoxESS H1-US): 30000 onwards is 0xFFFF, but the SunSpec
    # common block at 40000 has the model
    registers: dict[int, int] = dict.fromkeys(range(30000, 30020), 0xFFFF)
    registers.update({40000: 0x5375, 40001: 0x6E53})
    registers.update(dict(zip(range(40020, 40036), _packed("SIW200H S114 W20", 16), strict=True)))

    async def read_registers(start: int, count: int, *_args: Any) -> list[int]:
        return [registers.get(start + i, 0) for i in range(count)]

    client = MagicMock()
    client.read_registers = AsyncMock(side_effect=read_registers)
    client.close = AsyncMock()

    model, full_model = await ModbusController.autodetect(client, 1, {MAX_READ: 8})

    assert model == InverterModel.WEG_SIW200H_US
    assert full_model == "SIW200H S114 W20"


async def test_autodetect_sunspec_probe_failure_is_not_fatal(caplog: pytest.LogCaptureFixture) -> None:
    # 30000 onwards is unpopulated and the inverter also rejects reads of the SunSpec block. This must still be
    # reported as an unrecognised model (with the usual log line), not as a bare read error from the probe.
    async def read_registers(start: int, count: int, *_args: Any) -> list[int]:
        if start >= 40000:
            raise TimeoutError("Modbus read failed")
        return [0xFFFF] * count

    client = MagicMock()
    client.read_registers = AsyncMock(side_effect=read_registers)
    client.close = AsyncMock()

    with caplog.at_level(logging.DEBUG), pytest.raises(AutoconnectFailedError) as exc_info:
        await ModbusController.autodetect(client, 1, {MAX_READ: 8})

    assert isinstance(exc_info.value.__cause__, UnsupportedInverterError)
    assert "Did not recognise inverter model" in caplog.text
    assert "SunSpec probe failed" in caplog.text
