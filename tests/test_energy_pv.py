from unittest.mock import AsyncMock
from unittest.mock import Mock
from unittest.mock import patch

from custom_components.foxess_modbus.flow.flow_handler import FlowHandler
from custom_components.foxess_modbus.flow.inverter_data import InverterData
from custom_components.foxess_modbus.inverter_adapters import ADAPTERS


async def test_mixed_profiles_use_their_own_pv_channels() -> None:
    flow = FlowHandler()
    flow.hass = Mock()
    models = {"H3": 2, "H3_SMART": 4, "H3_PRO": 6, "WEG_SIW200H_US": 0}
    flow._all_inverters = [  # noqa: SLF001
        InverterData(inverter_base_model=model, entity_id_prefix=model.lower(), adapter=ADAPTERS["elfin_ew11"])
        for model in models
    ]
    manager = Mock(data=None, async_update=AsyncMock())
    with patch("homeassistant.components.energy.data.async_get_manager", new=AsyncMock(return_value=manager)):
        await flow.async_step_energy({"energy_dashboard": True})
    sources = manager.async_update.call_args.args[0]["energy_sources"]
    assert [x["stat_energy_from"] for x in sources if x["type"] == "solar"] == [
        f"sensor.{model.lower()}_pv{i}_energy_total" for model, count in models.items() for i in range(1, count + 1)
    ]
