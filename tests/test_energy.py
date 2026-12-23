"""Tests for the Energy Dashboard grid source format (see #1368)."""

from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock
from unittest.mock import MagicMock
from unittest.mock import patch

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry  # type: ignore[import-untyped]

from custom_components.foxess_modbus import async_migrate_entry
from custom_components.foxess_modbus import energy
from custom_components.foxess_modbus.const import DOMAIN
from custom_components.foxess_modbus.const import INVERTERS
from custom_components.foxess_modbus.energy import make_unified_grid_source
from custom_components.foxess_modbus.energy import migrate_legacy_grid_source
from custom_components.foxess_modbus.energy import migrate_legacy_grid_sources
from custom_components.foxess_modbus.flow.flow_handler import FlowHandler


class _UnifiedGridSource:
    __annotations__ = {"type": str, "stat_energy_from": str | None, "stat_energy_to": str | None}


class _LegacyGridSource:
    __annotations__ = {"type": str, "flow_from": list, "flow_to": list}


def _legacy_grid() -> dict[str, Any]:
    return {
        "type": "grid",
        "flow_from": [
            {
                "stat_energy_from": "sensor.inverter_a_grid_consumption_energy_total",
                "stat_cost": None,
                "entity_energy_price": None,
                "number_energy_price": None,
            },
            {
                "stat_energy_from": "sensor.inverter_b_grid_consumption_energy_total",
                "stat_cost": None,
                "entity_energy_price": None,
                "number_energy_price": None,
            },
        ],
        "flow_to": [
            {
                "stat_energy_to": "sensor.inverter_a_feed_in_energy_total",
                "stat_compensation": None,
                "entity_energy_price": None,
                "number_energy_price": None,
            },
            {
                "stat_energy_to": "sensor.inverter_b_feed_in_energy_total",
                "stat_compensation": None,
                "entity_energy_price": None,
                "number_energy_price": None,
            },
        ],
        "cost_adjustment_day": 0.0,
    }


def _handler(prefixes: list[str | None]) -> FlowHandler:
    handler = object.__new__(FlowHandler)
    handler.hass = MagicMock()
    handler._all_inverters = [SimpleNamespace(entity_id_prefix=prefix) for prefix in prefixes]  # type: ignore[misc]  # noqa: SLF001
    return handler


def test_uses_unified_grid_source_detects_schema(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(energy, "GridSourceType", _UnifiedGridSource)
    assert energy.uses_unified_grid_source()
    monkeypatch.setattr(energy, "GridSourceType", _LegacyGridSource)
    assert not energy.uses_unified_grid_source()


def test_migrate_legacy_grid_source_pairs_connections() -> None:
    sources = migrate_legacy_grid_source(_legacy_grid())
    assert len(sources) == 2
    assert sources[0] == {
        "type": "grid",
        "stat_energy_from": "sensor.inverter_a_grid_consumption_energy_total",
        "stat_energy_to": "sensor.inverter_a_feed_in_energy_total",
        "stat_cost": None,
        "entity_energy_price": None,
        "number_energy_price": None,
        "stat_compensation": None,
        "entity_energy_price_export": None,
        "number_energy_price_export": None,
    }
    assert sources[1]["stat_energy_from"] == "sensor.inverter_b_grid_consumption_energy_total"
    assert sources[1]["stat_energy_to"] == "sensor.inverter_b_feed_in_energy_total"


def test_migrate_legacy_grid_source_handles_export_only_and_power() -> None:
    sources = migrate_legacy_grid_source(
        {
            "type": "grid",
            "flow_from": [],
            "flow_to": [{"stat_energy_to": "sensor.export", "stat_compensation": None}],
            "power": [{"stat_rate": "sensor.grid_power"}],
            "cost_adjustment_day": 0.0,
        }
    )
    assert sources == [
        {
            "type": "grid",
            "stat_energy_from": None,
            "stat_energy_to": "sensor.export",
            "stat_cost": None,
            "entity_energy_price": None,
            "number_energy_price": None,
            "stat_compensation": None,
            "entity_energy_price_export": None,
            "number_energy_price_export": None,
            "stat_rate": "sensor.grid_power",
        }
    ]


def test_migrate_legacy_grid_sources_keeps_other_sources() -> None:
    solar = {"type": "solar", "stat_energy_from": "sensor.pv", "config_entry_solar_forecast": None}
    existing_unified = make_unified_grid_source("sensor.inverter_")
    assert migrate_legacy_grid_sources([solar, existing_unified]) is None

    migrated = migrate_legacy_grid_sources([solar, existing_unified, _legacy_grid()])
    assert migrated is not None
    assert migrated[0] == solar
    assert migrated[1] == existing_unified
    assert len(migrated) == 4
    assert all("flow_from" not in source for source in migrated)


async def test_setup_energy_dashboard_writes_unified_grid_sources() -> None:
    handler = _handler(["inverter_a", None])
    manager = MagicMock()
    manager.data = None
    manager.async_update = AsyncMock()

    with (
        patch(
            "custom_components.foxess_modbus.flow.flow_handler.data.async_get_manager",
            AsyncMock(return_value=manager),
        ),
        patch("custom_components.foxess_modbus.flow.flow_handler.uses_unified_grid_source", return_value=True),
    ):
        await FlowHandler._setup_energy_dashboard(handler)  # noqa: SLF001

    manager.async_update.assert_awaited_once()
    call = manager.async_update.await_args
    assert call is not None
    prefs = call.args[0]
    grids = [source for source in prefs["energy_sources"] if source["type"] == "grid"]
    assert grids == [
        make_unified_grid_source("sensor.inverter_a_"),
        make_unified_grid_source("sensor."),
    ]
    assert all("flow_from" not in source and "flow_to" not in source for source in grids)
    assert all("cost_adjustment_day" not in source for source in grids)


async def test_setup_energy_dashboard_keeps_legacy_grid_sources_on_old_ha() -> None:
    handler = _handler(["inverter_a", "inverter_b"])
    manager = MagicMock()
    manager.data = None
    manager.async_update = AsyncMock()

    with (
        patch(
            "custom_components.foxess_modbus.flow.flow_handler.data.async_get_manager",
            AsyncMock(return_value=manager),
        ),
        patch("custom_components.foxess_modbus.flow.flow_handler.uses_unified_grid_source", return_value=False),
    ):
        await FlowHandler._setup_energy_dashboard(handler)  # noqa: SLF001

    call = manager.async_update.await_args
    assert call is not None
    prefs = call.args[0]
    grids = [source for source in prefs["energy_sources"] if source["type"] == "grid"]
    assert len(grids) == 1
    assert len(grids[0]["flow_from"]) == 2
    assert grids[0]["flow_from"][0]["stat_energy_from"] == "sensor.inverter_a_grid_consumption_energy_total"
    assert grids[0]["flow_to"][1]["stat_energy_to"] == "sensor.inverter_b_feed_in_energy_total"


async def test_migrate_entry_repairs_legacy_energy_grid(hass: HomeAssistant) -> None:
    solar = {"type": "solar", "stat_energy_from": "sensor.pv", "config_entry_solar_forecast": None}
    entry = MockConfigEntry(domain=DOMAIN, version=7, data={INVERTERS: {}})
    entry.add_to_hass(hass)
    manager = MagicMock()
    manager.data = {"energy_sources": [solar, _legacy_grid()], "device_consumption": []}
    manager.async_update = AsyncMock()

    with (
        patch("custom_components.foxess_modbus.uses_unified_grid_source", return_value=True),
        patch(
            "custom_components.foxess_modbus.async_get_manager",
            AsyncMock(return_value=manager),
        ),
    ):
        assert await async_migrate_entry(hass, entry)

    assert entry.version == 8
    manager.async_update.assert_awaited_once()
    call = manager.async_update.await_args
    assert call is not None
    updated = call.args[0]
    assert updated["energy_sources"][0] == solar
    assert len(updated["energy_sources"]) == 3
    assert updated["energy_sources"][1]["stat_energy_from"] == "sensor.inverter_a_grid_consumption_energy_total"
    assert updated["energy_sources"][2]["stat_energy_to"] == "sensor.inverter_b_feed_in_energy_total"
    assert all("flow_from" not in source for source in updated["energy_sources"])


async def test_migrate_entry_leaves_legacy_energy_on_old_ha(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(domain=DOMAIN, version=7, data={INVERTERS: {}})
    entry.add_to_hass(hass)
    manager = MagicMock()
    manager.data = {"energy_sources": [_legacy_grid()]}
    manager.async_update = AsyncMock()

    with (
        patch("custom_components.foxess_modbus.uses_unified_grid_source", return_value=False),
        patch(
            "custom_components.foxess_modbus.async_get_manager",
            AsyncMock(return_value=manager),
        ),
    ):
        assert await async_migrate_entry(hass, entry)

    assert entry.version == 8
    manager.async_update.assert_not_awaited()
