"""Check which native inputs the H3 profiles provide for a shared-meter pair."""

import re
from unittest.mock import MagicMock

import pytest
from homeassistant.components.sensor import SensorEntity

from custom_components.foxess_modbus.entities.modbus_sensor import ModbusSensor
from custom_components.foxess_modbus.inverter_profiles import create_entities


@pytest.mark.parametrize(("model", "channels"), [("H3", 2), ("H3_SMART", 4), ("H3_PRO", 6)])
def test_parallel_inputs(model: str, channels: int) -> None:
    controller = MagicMock(
        inverter_details={
            "inverter_base": model,
            "inverter_conn": "AUX",
            "entity_id_prefix": "unit",
            "unique_id_prefix": "Unit",
            "friendly_name": "Unit",
        }
    )
    controller.read.return_value = None
    direct = create_entities(SensorEntity, controller, filter_depends_on_other_entites=False)
    units = {
        sensor.entity_description.key: sensor.native_unit_of_measurement
        for sensor in direct
        if isinstance(sensor, ModbusSensor)
    }
    strings = {key for key in units if re.fullmatch(r"pv[1-9][0-9]*_power", key)}
    assert strings == {f"pv{n}_power" for n in range(1, channels + 1)}
    for key in strings | {"inv_power_R", "inv_power_S", "inv_power_T", "battery_charge", "battery_discharge"}:
        assert units[key] == "kW"
    for key in ("solar_energy", "total_yield", "battery_charge", "battery_discharge"):
        for period in ("today", "total"):
            assert units[f"{key}_{period}"] == "kWh"
    if model == "H3":
        assert units["battery_soc"] == "%"
    else:
        assert units["battery_soc_1"] == units["battery_soc_2"] == "%"
