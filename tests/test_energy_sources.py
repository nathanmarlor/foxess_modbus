from unittest.mock import AsyncMock
from unittest.mock import Mock
from unittest.mock import patch

from custom_components.foxess_modbus.flow.flow_handler import FlowHandler
from custom_components.foxess_modbus.flow.inverter_data import InverterData
from custom_components.foxess_modbus.inverter_adapters import ADAPTERS


async def test_preserve_sources_and_skip_repeated_setup() -> None:
    flow = FlowHandler()
    flow.hass = Mock()
    flow._all_inverters = [  # noqa: SLF001
        InverterData(entity_id_prefix="roof", inverter_base_model="H3", adapter=ADAPTERS["elfin_ew11"])
    ]
    grid = {"type": "grid", "stat_energy_from": "sensor.external", "number_energy_price": 0.3}
    solar = {
        "type": "solar",
        "stat_energy_from": "sensor.roof_pv1_energy_total",
        "config_entry_solar_forecast": ["east"],
    }
    battery = {
        "type": "battery",
        "stat_energy_to": "sensor.roof_battery_charge_total",
        "stat_energy_from": "sensor.other",
    }
    original = [grid, solar, battery]
    manager = Mock(data={"energy_sources": original}, async_update=AsyncMock())
    with patch("homeassistant.components.energy.data.async_get_manager", new=AsyncMock(return_value=manager)):
        await flow.async_step_energy({"energy_dashboard": True, "energy_batteries": ["0"], "energy_meters": ["0"]})
        updated = manager.async_update.call_args.args[0]
        assert len(original) == 3
        assert updated["energy_sources"][:3] == original
        assert [x["stat_energy_from"] for x in updated["energy_sources"][3:]] == ["sensor.roof_pv2_energy_total"]
        manager.data = updated
        await flow.async_step_energy({"energy_dashboard": True, "energy_batteries": ["0"], "energy_meters": ["0"]})
        manager.async_update.assert_awaited_once()


async def test_empty_dashboard_gets_grid() -> None:
    flow = FlowHandler()
    flow.hass = Mock()
    flow._all_inverters = [InverterData(inverter_base_model="H3", adapter=ADAPTERS["elfin_ew11"])]  # noqa: SLF001
    manager = Mock(data=None, async_update=AsyncMock())
    with patch("homeassistant.components.energy.data.async_get_manager", new=AsyncMock(return_value=manager)):
        await flow.async_step_energy({"energy_dashboard": True, "energy_batteries": ["0"], "energy_meters": ["0"]})
    assert [x["type"] for x in manager.async_update.call_args.args[0]["energy_sources"]] == [
        "solar",
        "solar",
        "battery",
        "grid",
    ]


async def test_existing_solar_total_excludes_its_strings() -> None:
    flow = FlowHandler()
    flow.hass = Mock()
    flow._all_inverters = [  # noqa: SLF001
        InverterData(entity_id_prefix=name, inverter_base_model="H3", adapter=ADAPTERS["elfin_ew11"])
        for name in ("east", "west")
    ]
    total = {"type": "solar", "stat_energy_from": "sensor.east_solar_energy_total"}
    manager = Mock(data={"energy_sources": [total]}, async_update=AsyncMock())
    with patch("homeassistant.components.energy.data.async_get_manager", new=AsyncMock(return_value=manager)):
        await flow.async_step_energy({"energy_dashboard": True})
    sources = manager.async_update.call_args.args[0]["energy_sources"]
    assert [x["stat_energy_from"] for x in sources if x["type"] == "solar"] == [
        "sensor.east_solar_energy_total",
        "sensor.west_pv1_energy_total",
        "sensor.west_pv2_energy_total",
    ]
