import copy
import logging
import uuid
from typing import Any

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.config_entries import ConfigFlowResult
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.selector import selector

from ..const import ADAPTER_ID
from ..const import CONFIG_ENTRY_TITLE
from ..const import DOMAIN
from ..const import FRIENDLY_NAME
from ..const import INVERTER_MODEL
from ..const import INVERTER_VERSION
from ..const import INVERTERS
from ..const import MAX_READ
from ..const import MODBUS_TYPE
from ..const import POLL_RATE
from ..const import ROUND_SENSOR_VALUES
from ..const import UNIQUE_ID_PREFIX
from ..inverter_adapters import ADAPTERS
from ..inverter_profiles import Version
from ..inverter_profiles import inverter_connection_type_profile_from_config
from .adapter_flow_segment import AdapterFlowSegment
from .flow_handler_mixin import FlowHandlerMixin
from .inverter_data import InverterData

_LOGGER = logging.getLogger(__name__)


class OptionsHandler(FlowHandlerMixin, config_entries.OptionsFlow):
    """Options flow handler"""

    def __init__(self, config: config_entries.ConfigEntry) -> None:
        self._config = config
        self._selected_inverter_id: str | None = None

        self._adapter_segment: AdapterFlowSegment | None = None
        # Set while the user is adding a new inverter, rather than configuring an existing one
        self._new_inverter_data: InverterData | None = None

    async def async_step_init(self, _user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Start the config flow"""

        menu_options = ["select_inverter", "add_inverter"]
        # Removing the last inverter isn't allowed: delete the integration instead
        if len(self._config.data[INVERTERS]) > 1:
            menu_options.append("remove_inverter")
        return self.async_show_menu(step_id="init", menu_options=menu_options)

    async def async_step_select_inverter(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Let the user select their inverter, if they have multiple inverters"""

        if user_input is None and len(self._config.data[INVERTERS]) == 1:
            self._selected_inverter_id = next(iter(self._config.data[INVERTERS]))
            return await self.async_step_inverter_options_category()

        async def body(user_input: dict[str, Any]) -> ConfigFlowResult:
            self._selected_inverter_id = user_input["inverter"]
            return await self.async_step_inverter_options_category()

        schema = vol.Schema(
            {
                vol.Required("inverter"): selector(
                    {
                        "select": {
                            "options": [
                                {
                                    "label": self._create_label_for_inverter(inverter),
                                    "value": inverter_id,
                                }
                                for inverter_id, inverter in self._combined_config_for_all_inverters().items()
                            ]
                        }
                    }
                )
            }
        )

        return await self.with_default_form(body, user_input, "select_inverter", schema)

    async def async_step_inverter_options_category(self, _user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Let the user choose what sort of inverter options to configure"""

        assert self._selected_inverter_id is not None

        _, _, combined_config_options = self._config_for_inverter(self._selected_inverter_id)
        versions = inverter_connection_type_profile_from_config(combined_config_options).versions

        options = ["select_adapter_type"]
        if len(versions) > 1:
            options.append("version_settings")
        options.append("inverter_advanced_options")

        return self.async_show_menu(step_id="inverter_options_category", menu_options=options)

    async def async_step_add_inverter(self, _user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Start adding a new inverter to this config entry, re-using the steps from the config flow"""

        self._selected_inverter_id = None
        self._adapter_segment = None
        self._new_inverter_data = InverterData()
        return await self.async_step_select_adapter_type()

    async def async_step_friendly_name(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Let the user enter a friendly name for the inverter they're adding"""

        assert self._new_inverter_data is not None
        new_inverter_data = self._new_inverter_data

        async def friendly_name_complete() -> ConfigFlowResult:
            return self._save_new_inverter(new_inverter_data)

        return await self.friendly_name_step(
            user_input, new_inverter_data, self._existing_inverters_data(), friendly_name_complete
        )

    async def async_step_remove_inverter(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Let the user choose an inverter to remove"""

        if len(self._config.data[INVERTERS]) <= 1:
            return self.async_abort(reason="cannot_remove_last_inverter")

        async def body(user_input: dict[str, Any]) -> ConfigFlowResult:
            self._selected_inverter_id = user_input["inverter"]
            return await self.async_step_remove_inverter_confirm()

        schema = vol.Schema(
            {
                vol.Required("inverter"): selector(
                    {
                        "select": {
                            "options": [
                                {"label": self._create_label_for_inverter(inverter), "value": inverter_id}
                                for inverter_id, inverter in self._configured_inverters().items()
                            ]
                        }
                    }
                )
            }
        )
        return await self.with_default_form(body, user_input, "remove_inverter", schema)

    async def async_step_remove_inverter_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Show what will be removed, and require explicit confirmation"""

        inverter_id = self._selected_inverter_id
        assert inverter_id is not None
        _, _, combined = self._config_for_inverter(inverter_id)
        device_ids, entity_ids = self._registry_entries_for_inverter(inverter_id)

        errors: dict[str, str] = {}
        if user_input is not None:
            if not user_input.get("confirm"):
                errors["confirm"] = "confirm_required"
            else:
                return self._remove_inverter(inverter_id, remove_entities=user_input.get("remove_entities", True))

        schema = vol.Schema(
            {
                vol.Required("confirm", default=False): bool,
                vol.Required("remove_entities", default=True): bool,
            }
        )
        return self.async_show_form(
            step_id="remove_inverter_confirm",
            data_schema=self.add_suggested_values_to_schema(schema, user_input),
            errors=errors,
            description_placeholders={
                "inverter": self._create_label_for_inverter(combined),
                "entity_count": str(len(entity_ids)),
                "device_count": str(len(device_ids)),
                # Entities are matched on unique ID, built from the unique ID prefix. Adding an inverter sets that
                # prefix to the friendly name entered, so this is the name to use to re-attach kept entities. It can
                # differ from the friendly name on configs migrated from old versions.
                "reattach_name": combined[UNIQUE_ID_PREFIX] or "(leave the friendly name blank)",
            },
        )

    async def async_step_select_adapter_type(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if self._new_inverter_data is not None:
            if self._adapter_segment is None:

                async def new_inverter_adapter_segment_complete() -> ConfigFlowResult:
                    self._adapter_segment = None
                    return await self.async_step_friendly_name()

                self._adapter_segment = AdapterFlowSegment(
                    self,
                    self._new_inverter_data,
                    self._existing_inverters_data(),
                    new_inverter_adapter_segment_complete,
                )
            return await self._adapter_segment.async_step_select_adapter_type(user_input)

        async def adapter_segment_complete() -> ConfigFlowResult:
            assert self._adapter_segment is not None
            assert self._selected_inverter_id is not None

            _, options, _ = self._config_for_inverter(self._selected_inverter_id)
            options.update(self._inverter_data_to_dict(self._adapter_segment.inverter_data))
            self._adapter_segment = None

            return self._save_selected_inverter_options(options)

        if self._adapter_segment is None:
            inverter_configs = self._combined_config_for_all_inverters()
            other_inverters = []
            for inverter_id, _combined_config in inverter_configs.items():
                inverter_data = self._dict_to_inverter_data(_combined_config)
                if inverter_id == self._selected_inverter_id:
                    selected_inverter_data = inverter_data
                else:
                    other_inverters.append(inverter_data)
            self._adapter_segment = AdapterFlowSegment(
                self, selected_inverter_data, other_inverters, adapter_segment_complete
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

    async def async_step_version_settings(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Let the user configure their inverter version"""
        assert self._selected_inverter_id is not None

        _, options, combined_config_options = self._config_for_inverter(self._selected_inverter_id)

        async def body(user_input: dict[str, Any]) -> ConfigFlowResult:
            version = user_input.get("version")
            if version is None or version == "latest":
                options.pop(INVERTER_VERSION, None)
            else:
                options[INVERTER_VERSION] = version

            return self._save_selected_inverter_options(options)

        schema_parts: dict[Any, Any] = {}

        versions: list[Version | None] = sorted(  # type: ignore[type-var]
            inverter_connection_type_profile_from_config(combined_config_options).versions.keys()
        )
        assert len(versions) > 1

        version_options = []
        prev_version = None
        # The last element will be None, which means "latest"
        for version in versions[:-1]:
            assert version is not None
            # For the sake of clarity, we'll shown an exclusive range as the version one minor version below
            # (We don't know whether that version ever actually existed, but that doesn't matter here)
            if prev_version is None:
                label = f"Earlier than {version}"
            else:
                inclusive_end = Version(version.major, version.minor - 1)
                label = f"{inclusive_end}" if inclusive_end == prev_version else f"{prev_version} - {inclusive_end}"

            version_options.append({"label": label, "value": str(version)})
            prev_version = version
        version_options.append({"label": f"{versions[-2]} and higher", "value": "latest"})  # hass can't cope with None

        schema_parts[vol.Required("version", default=options.get(INVERTER_VERSION, "latest"))] = selector(
            {
                "select": {
                    "options": list(reversed(version_options)),
                    "mode": "dropdown",
                }
            }
        )

        schema = vol.Schema(schema_parts)

        description_placeholders = {
            # TODO: Will need changing if we let them set the friendly name / host / port
            "inverter": self._create_label_for_inverter(combined_config_options),
        }
        return await self.with_default_form(
            body,
            user_input,
            "version_settings",
            schema,
            description_placeholders=description_placeholders,
        )

    async def async_step_inverter_advanced_options(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Let the user set the selected inverter's advanced settings"""

        assert self._selected_inverter_id is not None

        _, options, combined_config_options = self._config_for_inverter(self._selected_inverter_id)

        current_adapter = ADAPTERS[combined_config_options[ADAPTER_ID]]

        async def body(user_input: dict[str, Any]) -> ConfigFlowResult:
            poll_rate = user_input.get("poll_rate")
            if poll_rate is not None:
                options[POLL_RATE] = poll_rate
            else:
                options.pop(POLL_RATE, None)

            if user_input.get("round_sensor_values", False):
                options[ROUND_SENSOR_VALUES] = True
            else:
                options.pop(ROUND_SENSOR_VALUES, None)

            max_read = user_input.get("max_read")
            if max_read is not None:
                options[MAX_READ] = max_read
            else:
                options.pop(MAX_READ, None)

            return self._save_selected_inverter_options(options)

        schema_parts: dict[Any, Any] = {}

        schema_parts[vol.Required("round_sensor_values", default=options.get(ROUND_SENSOR_VALUES, False))] = selector(
            {"boolean": {}}
        )
        schema_parts[
            vol.Optional(
                "poll_rate",
                description={"suggested_value": options.get(POLL_RATE)},
            )
        ] = vol.Any(None, vol.All(int, vol.Range(min=1)))
        schema_parts[vol.Optional("max_read", description={"suggested_value": options.get(MAX_READ)})] = vol.Any(
            None, vol.All(int, vol.Range(min=1))
        )

        schema = vol.Schema(schema_parts)

        inverter_config = current_adapter.config.inverter_config(combined_config_options[MODBUS_TYPE])
        description_placeholders = {
            # TODO: Will need changing if we let them set the friendly name / host / port
            "inverter": self._create_label_for_inverter(combined_config_options),
            "default_poll_rate": f"{inverter_config[POLL_RATE]}",
            "default_max_read": f"{inverter_config[MAX_READ]}",
        }

        return await self.with_default_form(
            body,
            user_input,
            "inverter_advanced_options",
            schema,
            description_placeholders=description_placeholders,
        )

    def _save_selected_inverter_options(self, inverter_options: dict[str, Any]) -> ConfigFlowResult:
        # We must not mutate any part of self._config.options, otherwise HA thinks we haven't changed the options
        options = copy.deepcopy(dict(self._config.options))
        options.setdefault(INVERTERS, {})[self._selected_inverter_id] = inverter_options

        return self.async_create_entry(title=CONFIG_ENTRY_TITLE, data=options)

    def _configured_inverters(self) -> dict[str, dict[str, Any]]:
        """Combined config for each inverter in the entry's data, ignoring any options left over for other IDs"""

        return {
            inverter_id: combined
            for inverter_id, combined in self._combined_config_for_all_inverters().items()
            if inverter_id in self._config.data[INVERTERS]
        }

    def _existing_inverters_data(self) -> list[InverterData]:
        """InverterData for every inverter already in this config entry, with any options applied"""

        result = []
        for combined_config in self._configured_inverters().values():
            inverter_data = self._dict_to_inverter_data(combined_config)
            # _dict_to_inverter_data only keeps the friendly name if there's an entity ID prefix. We need the real
            # value to make sure the new inverter's friendly name doesn't clash.
            inverter_data.friendly_name = combined_config.get(FRIENDLY_NAME) or None
            result.append(inverter_data)
        return result

    def _save_new_inverter(self, inverter_data: InverterData) -> ConfigFlowResult:
        """Append a new inverter to the config entry's data, leaving all existing inverters and options untouched"""

        # As with options, we must not mutate any part of self._config.data
        data = copy.deepcopy(dict(self._config.data))
        inverters = data[INVERTERS]

        existing_ids = {*inverters.keys(), *self._config.options.get(INVERTERS, {}).keys()}
        inverter_id = str(uuid.uuid4())
        while inverter_id in existing_ids:
            inverter_id = str(uuid.uuid4())
        inverters[inverter_id] = self._inverter_data_to_dict(inverter_data)

        # Updating the data triggers the update listener, which reloads the integration and sets up the new inverter.
        # We then finish the options flow with the options unchanged, which doesn't trigger a second reload.
        self.hass.config_entries.async_update_entry(self._config, data=data)
        self._new_inverter_data = None

        options = copy.deepcopy(dict(self._config.options))
        return self.async_create_entry(title=CONFIG_ENTRY_TITLE, data=options)

    def _registry_entries_for_inverter(self, inverter_id: str) -> tuple[set[str], set[str]]:
        """
        Find the device(s) and entities belonging to the given inverter, as (device IDs, entity IDs).

        Devices are identified by (DOMAIN, model, connection type, friendly name), see
        ModbusEntityMixin.device_info. We match on the friendly name and model: friendly names are unique within the
        config entry. If anything is ambiguous, we return nothing rather than risk touching another inverter.
        """

        inverters = self._configured_inverters()
        target = inverters[inverter_id]
        target_key = (target[INVERTER_MODEL], target[FRIENDLY_NAME] or "")
        other_keys = {(x[INVERTER_MODEL], x[FRIENDLY_NAME] or "") for i, x in inverters.items() if i != inverter_id}
        other_friendly_names = {x[FRIENDLY_NAME] or "" for i, x in inverters.items() if i != inverter_id}
        if target_key in other_keys or (target[FRIENDLY_NAME] or "") in other_friendly_names:
            _LOGGER.warning("Inverter %s can't be told apart from another inverter; leaving its entities", inverter_id)
            return set(), set()

        device_registry = dr.async_get(self.hass)
        device_ids: set[str] = set()
        for device in dr.async_entries_for_config_entry(device_registry, self._config.entry_id):
            for identifier in device.identifiers:
                parts = tuple(str(x) for x in identifier)
                if len(parts) == 4 and parts[0] == DOMAIN and (parts[1], parts[3]) == target_key:
                    device_ids.add(device.id)

        entity_registry = er.async_get(self.hass)
        entity_ids = {
            entity.entity_id
            for entity in er.async_entries_for_config_entry(entity_registry, self._config.entry_id)
            if entity.device_id is not None and entity.device_id in device_ids
        }
        return device_ids, entity_ids

    def _remove_inverter(self, inverter_id: str, *, remove_entities: bool) -> ConfigFlowResult:
        """Remove one inverter from the config entry, leaving all other inverters and their options untouched"""

        assert len(self._config.data[INVERTERS]) > 1
        device_ids, entity_ids = self._registry_entries_for_inverter(inverter_id)

        # As with options, we must not mutate any part of self._config.data / options
        data = copy.deepcopy(dict(self._config.data))
        del data[INVERTERS][inverter_id]
        options = copy.deepcopy(dict(self._config.options))
        options.get(INVERTERS, {}).pop(inverter_id, None)

        if remove_entities:
            entity_registry = er.async_get(self.hass)
            for entity_id in entity_ids:
                entity_registry.async_remove(entity_id)
            device_registry = dr.async_get(self.hass)
            for device_id in device_ids:
                device = device_registry.async_get(device_id)
                if device is None:
                    continue
                # HA 2026.9+: a device has a single config_entry_id, and detaching it via remove_config_entry_id is
                # deprecated (config_entries remains only as a deprecated shim). Older HA: config_entries is a set, and
                # the device may be shared with another integration.
                if hasattr(device, "config_entry_id"):
                    owners = {device.config_entry_id}
                else:
                    owners = set(device.config_entries)
                if owners == {self._config.entry_id}:
                    device_registry.async_remove_device(device_id)
                else:
                    # Only possible on older HA: leave the device to the other integration(s)
                    device_registry.async_update_device(device_id, remove_config_entry_id=self._config.entry_id)

        # Update data and options together: each separate update fires the update listener, and two overlapping reloads
        # break the entry. Finishing the flow with the same options then doesn't fire it again.
        self.hass.config_entries.async_update_entry(self._config, data=data, options=options)
        self._selected_inverter_id = None
        return self.async_create_entry(title=CONFIG_ENTRY_TITLE, data=options)

    # Returns config, options, combined
    def _config_for_inverter(self, inverter_id: str) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
        config = copy.deepcopy(dict(self._config.data[INVERTERS].get(inverter_id, {})))
        options = copy.deepcopy(dict(self._config.options.get(INVERTERS, {}).get(inverter_id, {})))
        combined = copy.deepcopy(config)
        combined.update(options)
        return config, options, combined

    def _combined_config_for_all_inverters(self) -> dict[str, Any]:
        inverter_ids: set[str] = {
            *self._config.data[INVERTERS].keys(),
            *self._config.options.get(INVERTERS, {}).keys(),
        }
        result = {}
        for inverter_id in inverter_ids:
            _, _, combined = self._config_for_inverter(inverter_id)
            result[inverter_id] = combined

        return result
