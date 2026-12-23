"""Validate charge period blocks before writing."""

from datetime import time
from unittest.mock import AsyncMock
from unittest.mock import MagicMock

import pytest
from homeassistant.exceptions import HomeAssistantError

from custom_components.foxess_modbus.services.update_charge_period_service import ChargePeriod
from custom_components.foxess_modbus.services.update_charge_period_service import _set_charge_periods


@pytest.mark.parametrize("last", [11, 12, 13])
async def test_only_contiguous_charge_periods(last: int) -> None:
    controller = MagicMock()
    controller.write_registers = AsyncMock()
    addresses = MagicMock(period_start_address=10, period_end_address=11, enable_charge_from_grid_address=last)
    controller.charge_periods = [MagicMock(addresses=addresses)]
    periods = [ChargePeriod(False, False, time(), time())]
    if last == 12:
        await _set_charge_periods(controller, periods)
        controller.write_registers.assert_awaited_once_with(10, [0, 0, 0])
    else:
        with pytest.raises(HomeAssistantError, match="contiguous"):
            await _set_charge_periods(controller, periods)
        controller.write_registers.assert_not_called()


async def test_sorted_write_preserves_values() -> None:
    controller = MagicMock(write_registers=AsyncMock())
    addresses = MagicMock(period_start_address=11, period_end_address=12, enable_charge_from_grid_address=10)
    controller.charge_periods = [MagicMock(addresses=addresses)]
    await _set_charge_periods(controller, [ChargePeriod(True, True, time(1, 2), time(3, 4))])
    controller.write_registers.assert_awaited_once_with(10, [1, 258, 772])


async def test_empty_profile_does_not_write() -> None:
    controller = MagicMock(charge_periods=[], write_registers=AsyncMock())
    with pytest.raises(HomeAssistantError):
        await _set_charge_periods(controller, [])
    controller.write_registers.assert_not_called()
