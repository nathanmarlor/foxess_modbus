from unittest.mock import AsyncMock
from unittest.mock import Mock
from unittest.mock import patch

import pytest

from custom_components.foxess_modbus.flow.flow_handler import FlowHandler
from custom_components.foxess_modbus.flow.inverter_data import InverterData
from custom_components.foxess_modbus.inverter_adapters import ADAPTERS


@pytest.mark.parametrize(("batteries", "meters"), [([], []), (["0"], ["0"]), (["1"], ["0"]), (["0", "1"], ["0", "1"])])
async def test_select_energy_devices(batteries: list[str], meters: list[str]) -> None:
    flow = FlowHandler()
    flow.hass = Mock()
    prefixes = ["master", "second"]
    flow._all_inverters = [  # noqa: SLF001
        InverterData(entity_id_prefix=name, inverter_base_model="H3", adapter=ADAPTERS["elfin_ew11"])
        for name in prefixes
    ]
    manager = Mock(data=None, async_update=AsyncMock())
    with patch("homeassistant.components.energy.data.async_get_manager", new=AsyncMock(return_value=manager)):
        await flow.async_step_energy({"energy_dashboard": True, "energy_batteries": batteries, "energy_meters": meters})
    sources = manager.async_update.call_args.args[0]["energy_sources"]
    assert sum(x["type"] == "solar" for x in sources) == 4
    assert [x["stat_energy_to"] for x in sources if x["type"] == "battery"] == [
        f"sensor.{prefixes[int(i)]}_battery_charge_total" for i in batteries
    ]
    grid = [x for x in sources if x["type"] == "grid"]
    assert len(grid) == int(bool(meters))
    if grid:
        assert [x["stat_energy_from"] for x in grid[0]["flow_from"]] == [
            f"sensor.{prefixes[int(i)]}_grid_consumption_energy_total" for i in meters
        ]
