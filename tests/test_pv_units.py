"""PV totals must not depend on the display units of individual strings (#1333)."""

from unittest.mock import MagicMock
from unittest.mock import patch

import pytest
from homeassistant.core import HomeAssistant

from custom_components.foxess_modbus.entities.entity_descriptions import ENTITIES
from custom_components.foxess_modbus.entities.modbus_lambda_sensor import ModbusLambdaSensor
from custom_components.foxess_modbus.entities.modbus_lambda_sensor import ModbusLambdaSensorDescription


@pytest.mark.parametrize(
    ("reading", "unit", "second", "expected"),
    [
        ("119", "W", "0", 0.119),
        ("0.119", "kW", "0", 0.119),
        ("119", "W", "0.081", 0.2),
        ("0", "W", "0", 0),
        ("119", "W", None, 0.119),
        ("unknown", "W", "1", None),
        ("unavailable", "kW", "1", None),
        ("119", "kWh", "0", None),
        ("119", None, "0", None),
        ("NaN", "W", "1", None),
        ("inf", "kW", "0", None),
    ],
)
async def test_pv_power_units(
    hass: HomeAssistant, reading: str, unit: str | None, second: str | None, expected: float | None
) -> None:
    description = next(
        d
        for d in ENTITIES
        if isinstance(d, ModbusLambdaSensorDescription) and d.key == "pv_power_now" and len(d.sources) == 2
    )
    controller = MagicMock()
    controller.inverter_details = {"entity_id_prefix": "h10", "unique_id_prefix": "H10", "friendly_name": "H10"}
    ids = ["sensor.h10_pv1_power", "sensor.h10_pv2_power"]
    sensor = ModbusLambdaSensor(controller, description, ids, description.method)
    sensor.hass = hass
    hass.states.async_set(ids[0], "0.5", {"unit_of_measurement": "kW"})
    if second is not None:
        hass.states.async_set(ids[1], second, {"unit_of_measurement": "kW"})
    with patch.object(sensor, "schedule_update_ha_state"):
        await sensor.async_added_to_hass()
        try:
            assert sensor.native_value is not None
            hass.states.async_set(ids[0], reading, {"unit_of_measurement": unit} if unit else {})
            await hass.async_block_till_done()
            assert sensor.native_unit_of_measurement == "kW"
            if expected is None:
                assert sensor.native_value is None
            else:
                assert sensor.native_value == pytest.approx(expected)
        finally:
            await sensor.async_will_remove_from_hass()
