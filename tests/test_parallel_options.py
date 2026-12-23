"""Parallel membership belongs to the entry, not the selected inverter."""

from typing import Any
from unittest.mock import MagicMock

import pytest
import voluptuous as vol

from custom_components.foxess_modbus.flow.options_handler import OptionsHandler


def handler() -> OptionsHandler:
    devices = {
        key: {"inverter_base": model, "host": key, "modbus_slave": 247, "friendly_name": key, "inverter_conn": "AUX"}
        for key, model in [("b", "H3_SMART"), ("a", "H3")]
    }
    entry = MagicMock(data={"inverters": devices}, options={"other": True})
    return OptionsHandler(entry)


async def test_opt_in_and_remove() -> None:
    flow = handler()
    form: Any = await flow.async_step_parallel_site()
    validate = form["data_schema"]
    assert validate({})["master"] == "none"
    for invalid in [{"master": "other"}, {"first_kwh": -1}, {"second_kwh": float("inf")}, {"first_kwh": float("nan")}]:
        with pytest.raises(vol.Invalid):
            validate(invalid)
    result: Any = await flow.async_step_parallel_site(validate({"master": "b", "first_kwh": 8.64}))
    assert result["data"] == {"parallel_site": {"master": "b", "capacities": {"a": 8.64, "b": 0}}, "other": True}
    entry = MagicMock(data=flow._config.data, options=result["data"])  # noqa: SLF001
    flow = OptionsHandler(entry)
    form = await flow.async_step_parallel_site()
    changed = form["data_schema"]({"master": "a"})
    assert changed["first_kwh"] == 8.64 and changed["second_kwh"] == 0
    removed: Any = await flow.async_step_parallel_site(form["data_schema"]({"master": "none"}))
    assert removed["data"] == {"other": True}


@pytest.mark.parametrize("change", [{"inverter_base": "H1"}, {"host": "a"}])
async def test_pair_menu(change: dict[str, str]) -> None:
    flow = handler()
    flow._selected_inverter_id = "a"  # noqa: SLF001
    menu: Any = await flow.async_step_inverter_options_category()
    assert "parallel_site" in menu["menu_options"]
    flow._config.data["inverters"]["b"].update(change)  # noqa: SLF001
    menu = await flow.async_step_inverter_options_category()
    assert "parallel_site" not in menu["menu_options"]
