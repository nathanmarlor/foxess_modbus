import uuid
from datetime import datetime
from datetime import timezone
from typing import Any
from typing import Awaitable
from typing import Callable

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.components.energy import data
from homeassistant.components.energy.data import BatterySourceType
from homeassistant.components.energy.data import EnergyPreferencesUpdate
from homeassistant.components.energy.data import FlowFromGridSourceType
from homeassistant.components.energy.data import FlowToGridSourceType
from homeassistant.components.energy.data import GridSourceType
from homeassistant.components.energy.data import SolarSourceType
from homeassistant.config_entries import ConfigFlowResult
from homeassistant.core import callback
from homeassistant.helpers.selector import selector

from ..const import CONFIG_ENTRY_TITLE
from ..const import CONFIG_SAVE_TIME
from ..const import DOMAIN
from ..const import INVERTERS
from ..inverter_adapters import ADAPTERS
from ..inverter_adapters import InverterAdapter
from ..inverter_adapters import InverterAdapterType
from .adapter_flow_segment import AdapterFlowSegment
from .flow_handler_mixin import FlowHandlerMixin
from .inverter_data import InverterData
from .options_handler import OptionsHandler


class FlowHandler(FlowHandlerMixin, config_entries.ConfigFlow, domain=DOMAIN):
    """Config flow for foxess_modbus."""

    VERSION = 7
    CONNECTION_CLASS = config_entries.CONN_CLASS_LOCAL_POLL

    def __init__(self) -> None:
        """Initialize."""
        self._inverter_data = InverterData()
        self._all_inverters: list[InverterData] = []

        self._adapter_segment: AdapterFlowSegment | None = None

    async def async_step_user(self, _user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Handle a flow initialized by the user."""

        await self.async_set_unique_id(DOMAIN)
        self._abort_if_unique_id_configured()

        return await self.async_step_select_adapter_type()

    async def async_step_select_adapter_type(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        async def adapter_segment_complete() -> ConfigFlowResult:
            self._adapter_segment = None
            return await self.async_step_friendly_name()

        if self._adapter_segment is None:
            self._adapter_segment = AdapterFlowSegment(
                self, self._inverter_data, self._all_inverters, adapter_segment_complete
            )
        return await self._adapter_segment.async_step_select_adapter_type(user_input)

    async def async_step_select_adapter_model(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        assert self._adapter_segment is not None
        return await self._adapter_segment.async_step_select_adapter_model(user_input)

    async def async_step_tcp_adapter(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        assert self._adapter_segment is not None
        return await self._adapter_segment.async_step_tcp_adapter(user_input)

    async def async_step_serial_adapter(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        assert self._adapter_segment is not None
        return await self._adapter_segment.async_step_serial_adapter(user_input)

    async def async_step_friendly_name(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Let the user enter a friendly name for their inverter"""

        async def friendly_name_complete() -> ConfigFlowResult:
            self._all_inverters.append(self._inverter_data)
            self._inverter_data = InverterData()
            return await self.async_step_add_another_inverter()

        return await self.friendly_name_step(
            user_input, self._inverter_data, self._all_inverters, friendly_name_complete
        )

    async def async_step_add_another_inverter(self, _user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Let the user choose whether to add another inverter"""

        options = ["select_adapter_type", "energy"]
        return self.async_show_menu(step_id="add_another_inverter", menu_options=options)

    async def async_step_energy(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Let the user choose whether to set up the energy dashboard"""

        async def body(user_input: dict[str, Any]) -> ConfigFlowResult:
            if user_input["energy_dashboard"]:
                await self._setup_energy_dashboard()
            return self.async_create_entry(title=CONFIG_ENTRY_TITLE, data=self._create_entry_data())

        schema = vol.Schema(
            {
                vol.Required("energy_dashboard", default=False): bool,
            }
        )

        return await self.with_default_form(
            body,
            user_input,
            "energy",
            schema,
            description_placeholders={
                "energy_link": "https://my.home-assistant.io/redirect/config_energy",
            },
        )

    def _create_entry_data(self) -> dict[str, Any]:
        """Create the config entry for all inverters in self._all_inverters"""

        entry: dict[str, Any] = {INVERTERS: {}}
        for inverter in self._all_inverters:
            inverter_config = self._inverter_data_to_dict(inverter)
            entry[INVERTERS][str(uuid.uuid4())] = inverter_config
        entry[CONFIG_SAVE_TIME] = datetime.now(timezone.utc)
        return entry

    async def _select_adapter_model_helper(
        self,
        step_id: str,
        user_input: dict[str, Any] | None,
        adapter_type: InverterAdapterType,
        complete_callback: Callable[[InverterAdapter], Awaitable[ConfigFlowResult]],
        description_placeholders: dict[str, str] | None = None,
    ) -> ConfigFlowResult:
        """Helper used in the steps which let the user select their adapter model"""

        async def body(user_input: dict[str, Any]) -> ConfigFlowResult:
            return await complete_callback(ADAPTERS[user_input["adapter_id"]])

        adapters = [x for x in ADAPTERS.values() if x.adapter_type == adapter_type]

        schema = vol.Schema(
            {
                vol.Required("adapter_id"): selector(
                    {
                        "select": {
                            "options": [x.adapter_id for x in adapters],
                            "translation_key": "inverter_adapter_models",
                        }
                    }
                )
            }
        )

        return await self.with_default_form(
            body,
            user_input,
            step_id,
            schema,
            description_placeholders=description_placeholders,
        )

    async def _setup_energy_dashboard(self) -> None:
        """Setup Energy Dashboard"""

        manager = await data.async_get_manager(self.hass)

        entity_id_prefixes = [x.entity_id_prefix for x in self._all_inverters]

        def _prefix_name(name: str | None) -> str:
            return f"sensor.{name}_" if name else "sensor."

        energy_prefs = EnergyPreferencesUpdate(energy_sources=[])  # type: ignore
        for entity_id_prefix in entity_id_prefixes:
            name_prefix = _prefix_name(entity_id_prefix)
            energy_prefs["energy_sources"].extend(
                [
                    SolarSourceType(
                        type="solar",
                        stat_energy_from=f"{name_prefix}pv1_energy_total",
                        config_entry_solar_forecast=None,
                    ),
                    SolarSourceType(
                        type="solar",
                        stat_energy_from=f"{name_prefix}pv2_energy_total",
                        config_entry_solar_forecast=None,
                    ),
                    BatterySourceType(
                        type="battery",
                        stat_energy_to=f"{name_prefix}battery_charge_total",
                        stat_energy_from=f"{name_prefix}battery_discharge_total",
                    ),
                ]
            )

        grid_source = GridSourceType(type="grid", flow_from=[], flow_to=[], cost_adjustment_day=0.0)
        for entity_id_prefix in entity_id_prefixes:
            name_prefix = _prefix_name(entity_id_prefix)
            grid_source["flow_from"].append(
                FlowFromGridSourceType(
                    stat_energy_from=f"{name_prefix}grid_consumption_energy_total",
                    stat_cost=None,
                    entity_energy_price=None,
                    number_energy_price=None,
                )
            )
            grid_source["flow_to"].append(
                FlowToGridSourceType(
                    stat_energy_to=f"{name_prefix}feed_in_energy_total",
                    stat_compensation=None,
                    entity_energy_price=None,
                    number_energy_price=None,
                )
            )
        energy_prefs["energy_sources"].append(grid_source)

        await manager.async_update(energy_prefs)

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> config_entries.OptionsFlow:
        """Get the options flow for this handler."""
        return OptionsHandler(config_entry)
