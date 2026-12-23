"""Totals use native inputs and cannot silently lose a participant."""

from datetime import timedelta
from unittest.mock import MagicMock
from unittest.mock import patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from custom_components.foxess_modbus.entities.site_sensor import SiteSensor
from custom_components.foxess_modbus.entities.site_sensor import site_sensors


def pair() -> dict[str, tuple[MagicMock, dict[str, MagicMock]]]:
    members = {}
    for name, count in (("a", 2), ("b", 6)):
        controller = MagicMock(
            is_connected=True,
            inverter_details={
                "inverter_base": "H3" if count == 2 else "H3_PRO",
                "host": name,
                "modbus_slave": 247,
                "poll_rate": 10,
            },
        )
        keys = [f"pv{n + 1}_power" for n in range(count)] + [
            "inv_power_R",
            "inv_power_S",
            "inv_power_T",
            "battery_charge",
            "battery_discharge",
            "battery_soc",
            "pv_power_now",
            "load_power",
            "grid_consumption_energy_total",
        ]
        keys.extend(
            f"{k}_{period}"
            for k in ("solar_energy", "total_yield", "battery_charge", "battery_discharge")
            for period in ("today", "total")
        )
        sensors = {key: MagicMock(native_value=0.25, addresses=[i], available=True) for i, key in enumerate(keys)}
        sensors["battery_soc"].native_value = 8 if name == "a" else 80
        members[name] = (controller, sensors)
    return members


def test_explicit_pair_only() -> None:
    members = pair()
    options = {"master": "a", "capacities": {"a": 0, "b": 0}}
    assert not site_sensors("id", {}, members)
    assert not site_sensors("id", dict(options, master="c"), members)
    assert not site_sensors("id", dict(options, capacities={"a": 0, "c": 0}), members)
    assert len(site_sensors("id", options, members)) == 6
    members["b"][0].inverter_details["host"] = "a"
    assert not site_sensors("id", options, members)


@pytest.mark.parametrize("second", [0, 17.28])
async def test_totals(hass: HomeAssistant, second: float) -> None:
    members = pair()
    config = {"master": "a", "capacities": {"a": 8.64, "b": second}}
    sensors = {s.key: s for s in site_sensors("id", config, members)}
    assert len(sensors) == 15
    with patch.object(SiteSensor, "async_write_ha_state"):
        for sensor in sensors.values():
            sensor.hass = hass
            await sensor.async_added_to_hass()
            for sample in sensor.samples:
                assert sample.addresses == []
                sample.update_callback(set(range(32)))
        await hass.async_block_till_done()
        assert sensors["pv_power"].native_value == 2
        assert sensors["inverter_power"].native_value == 1.5
        assert sensors["battery_soc"].native_value == pytest.approx(56 if second else 8)
        assert sensors["battery_energy"].native_value == pytest.approx(0.6912 + 0.8 * second)
        assert sensors["battery_capacity"].native_value == pytest.approx(8.64 + second)
        assert sensors["battery_charge"].native_value == (0.5 if second else 0.25)
        assert sensors["battery_discharge_total"].native_value == (0.5 if second else 0.25)
        assert sensors["solar_energy_total"].native_value == 0.5
        today = sensors["solar_energy_today"]
        today.samples[0].day = dt_util.now().date() - timedelta(days=1)
        today.refresh()
        assert not today.available
        pv = sensors["pv_power"]
        members["b"][1]["pv1_power"].native_value = None
        pv.refresh()
        assert not pv.available and pv.native_value is None
        ac = sensors["inverter_power"]
        members["b"][1]["inv_power_R"].native_value = -0.75
        ac.refresh()
        assert ac.native_value == pytest.approx(0.5)
        ac.samples[1]._expire()  # noqa: SLF001
        assert not ac.available
        soc = sensors["battery_soc"]
        members["a"][1]["battery_soc"].native_value = 101
        soc.refresh()
        assert not soc.available
        members["b"][0].is_connected = False
        sensors["solar_energy_total"].samples[1].is_connected_changed_callback()
        assert not sensors["solar_energy_total"].available
        for sensor in sensors.values():
            sensor._call_on_remove_callbacks()  # noqa: SLF001
            assert all(sample.closed for sample in sensor.samples)
