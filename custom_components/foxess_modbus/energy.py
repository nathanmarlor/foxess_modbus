"""Helpers for Home Assistant Energy Dashboard preferences."""

from typing import Any

from homeassistant.components.energy.data import GridSourceType


def uses_unified_grid_source() -> bool:
    """Return True when Home Assistant expects the unified grid source format.

    Home Assistant 2026.3 replaced the legacy grid source (``flow_from`` /
    ``flow_to`` arrays) with one grid source per connection using top-level
    ``stat_energy_from`` / ``stat_energy_to`` keys.
    """

    return "flow_from" not in getattr(GridSourceType, "__annotations__", {})


def make_unified_grid_source(name_prefix: str) -> dict[str, Any]:
    """Create a unified grid source for one inverter."""

    return {
        "type": "grid",
        "stat_energy_from": f"{name_prefix}grid_consumption_energy_total",
        "stat_energy_to": f"{name_prefix}feed_in_energy_total",
        "stat_cost": None,
        "entity_energy_price": None,
        "number_energy_price": None,
        "stat_compensation": None,
        "entity_energy_price_export": None,
        "number_energy_price_export": None,
    }


def migrate_legacy_grid_source(old_grid: dict[str, Any]) -> list[dict[str, Any]]:
    """Split a legacy grid source (flow_from/flow_to arrays) into unified grid sources.

    Each flow_from[i] / flow_to[i] / power[i] triple becomes grid connection i,
    which is the same pairing Home Assistant applies to its own legacy data.
    """

    flow_from = old_grid.get("flow_from", [])
    flow_to = old_grid.get("flow_to", [])
    power_list = old_grid.get("power", [])

    new_sources: list[dict[str, Any]] = []
    for index in range(max(len(flow_from), len(flow_to), len(power_list))):
        source: dict[str, Any] = {"type": "grid"}

        if index < len(flow_from):
            flow = flow_from[index]
            source["stat_energy_from"] = flow.get("stat_energy_from") or None
            source["stat_cost"] = flow.get("stat_cost")
            source["entity_energy_price"] = flow.get("entity_energy_price")
            source["number_energy_price"] = flow.get("number_energy_price")
        else:
            source["stat_energy_from"] = None
            source["stat_cost"] = None
            source["entity_energy_price"] = None
            source["number_energy_price"] = None

        if index < len(flow_to):
            flow = flow_to[index]
            source["stat_energy_to"] = flow.get("stat_energy_to") or None
            source["stat_compensation"] = flow.get("stat_compensation")
            source["entity_energy_price_export"] = flow.get("entity_energy_price")
            source["number_energy_price_export"] = flow.get("number_energy_price")
        else:
            source["stat_energy_to"] = None
            source["stat_compensation"] = None
            source["entity_energy_price_export"] = None
            source["number_energy_price_export"] = None

        if index < len(power_list):
            power = power_list[index]
            if "power_config" in power:
                source["power_config"] = power["power_config"]
            if "stat_rate" in power:
                source["stat_rate"] = power["stat_rate"]

        new_sources.append(source)

    return new_sources


def migrate_legacy_grid_sources(energy_sources: list[Any]) -> list[Any] | None:
    """Convert legacy grid sources in an energy source list.

    Returns the new list when at least one legacy grid source was converted,
    otherwise returns None.
    """

    migrated: list[Any] = []
    changed = False
    for source in energy_sources:
        if source.get("type") == "grid" and "flow_from" in source:
            migrated.extend(migrate_legacy_grid_source(source))
            changed = True
        else:
            migrated.append(source)

    return migrated if changed else None
