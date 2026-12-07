import re
from typing import TYPE_CHECKING
from typing import Any
from typing import Awaitable
from typing import Callable

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.config_entries import ConfigFlowResult
from homeassistant.helpers import config_validation as cv
from slugify import slugify

from ..const import ADAPTER_ID
from ..const import ENTITY_ID_PREFIX
from ..const import FRIENDLY_NAME
from ..const import HOST
from ..const import INVERTER_BASE
from ..const import INVERTER_CONN
from ..const import INVERTER_MODEL
from ..const import MODBUS_SLAVE
from ..const import MODBUS_TYPE
from ..const import UNIQUE_ID_PREFIX
from ..inverter_adapters import ADAPTERS
from .inverter_data import InverterData

if TYPE_CHECKING:
    _FlowHandlerMixinBase = config_entries.ConfigFlow
else:
    _FlowHandlerMixinBase = object


class FlowHandlerMixin(_FlowHandlerMixinBase):
    """Mixin for config flow / options flow classes, providing common functionality"""

    async def with_default_form(
        self,
        body: Callable[[dict[str, Any]], Awaitable[ConfigFlowResult | None]],
        user_input: dict[str, Any] | None,
        step_id: str,
        data_schema: vol.Schema,
        *,
        suggested_values: dict[str, Any] | None = None,
        description_placeholders: dict[str, str] | None = None,
    ) -> ConfigFlowResult:
        """
        If user_input is not None, call body() and return the result.
        If body throws a ValidationFailedException, or returns None, or user_input is None,
        show the default form specified by step_id and data_schema
        """

        errors: dict[str, str] | None = None
        if user_input is not None:
            try:
                result = await body(user_input)
                if result is not None:
                    return result
            except ValidationFailedError as ex:
                errors = ex.errors
                if ex.errors:
                    if description_placeholders is None:
                        description_placeholders = ex.error_placeholders
                    elif ex.error_placeholders is not None:
                        description_placeholders.update(ex.error_placeholders)

        schema_with_input = self.add_suggested_values_to_schema(data_schema, user_input)
        if suggested_values:
            schema_with_input = self.add_suggested_values_to_schema(schema_with_input, suggested_values)
        return self.async_show_form(
            step_id=step_id,
            data_schema=schema_with_input,
            errors=errors,
            description_placeholders=description_placeholders,
        )

    async def friendly_name_step(
        self,
        user_input: dict[str, Any] | None,
        inverter_data: InverterData,
        other_inverters: list[InverterData],
        on_complete: Callable[[], Awaitable[ConfigFlowResult]],
    ) -> ConfigFlowResult:
        """
        Let the user enter a friendly name (and optionally an entity ID prefix) for inverter_data, ensuring that
        it doesn't clash with any of other_inverters. Calls on_complete once inverter_data has been populated.
        Used by both the config flow and the options flow's "add inverter" step.
        """

        # This is a bit involved, so we'll avoid _with_default_form

        # Inverters loaded from a config entry may have None or "" for an unset name/prefix: treat them the same
        other_friendly_names = {x.friendly_name or "" for x in other_inverters}
        other_entity_id_prefixes = {x.entity_id_prefix or "" for x in other_inverters}
        other_unique_id_prefixes = {x.unique_id_prefix or "" for x in other_inverters}

        def generate_entity_id_prefix(friendly_name: str | None) -> str:
            return slugify(friendly_name, separator="_").strip("_") if friendly_name else ""

        def is_unique_entity_id_prefix(entity_id_prefix: str) -> bool:
            return (entity_id_prefix or "") not in other_entity_id_prefixes

        show_entity_id_prefix_input = False
        errors = {}
        if user_input:
            ready_to_submit = True
            entity_id_prefix = None

            friendly_name = user_input.get("friendly_name", "")
            autogenerate_entity_id_prefix = user_input.get("autogenerate_entity_id_prefix", True)

            # The friendly name is also used as the unique ID prefix (see below), and that must never clash
            if (friendly_name or "") in other_friendly_names or (friendly_name or "") in other_unique_id_prefixes:
                errors["friendly_name"] = "duplicate_friendly_name"
            else:
                # 1. If they unchecked "auto-generate entity ID prefix"...
                if not autogenerate_entity_id_prefix:
                    # a. If we haven't yet shown the input box, then show this and pre-populate with our guess. Don't
                    #    check whether our value is valid at this point
                    if "entity_id_prefix" not in user_input:
                        show_entity_id_prefix_input = True
                        ready_to_submit = False
                        user_input["entity_id_prefix"] = generate_entity_id_prefix(friendly_name)
                    # b. If they input a value (or submitted our auto-generated value), validate it
                    else:
                        entity_id_prefix = user_input["entity_id_prefix"]
                        show_entity_id_prefix_input = True
                        if entity_id_prefix and (
                            not re.fullmatch(r"[a-z0-9_]+", entity_id_prefix)
                            or entity_id_prefix.startswith("_")
                            or entity_id_prefix.endswith("_")
                        ):
                            errors["entity_id_prefix"] = "invalid_entity_id_prefix"
                        elif not is_unique_entity_id_prefix(entity_id_prefix):
                            errors["entity_id_prefix"] = "duplicate_entity_id_prefix"

                # 2. If checked "auto-generate entity ID prefix"...
                else:
                    # Try and generate one ourselves
                    entity_id_prefix = generate_entity_id_prefix(friendly_name)
                    # a. If it's not unique, then show an error, show an input box, and check the "specify an entity
                    #    ID" checkbox
                    if not is_unique_entity_id_prefix(entity_id_prefix):
                        show_entity_id_prefix_input = True
                        user_input["autogenerate_entity_id_prefix"] = False
                        user_input["entity_id_prefix"] = entity_id_prefix
                        errors["entity_id_prefix"] = "unable_to_generate_entity_id_prefix"

            # If we got to here, then we're all good. Don't move on if they checked the "specify entity ID prefix"
            # checkbox
            if ready_to_submit and not errors:
                assert entity_id_prefix is not None
                inverter_data.entity_id_prefix = entity_id_prefix
                # It would probably make more sense to use the entity_id_prefix here, but for a long time the
                # friendly_name and entity_id_prefix were the same (i.e. not slugified). We keep this behaviour
                # (allowing spaces, special chars, etc in the friendly name) so that if someone removes and
                # re-adds the integration using the same friendly_name, their unique IDs stay the same.
                inverter_data.unique_id_prefix = friendly_name
                inverter_data.friendly_name = friendly_name
                return await on_complete()

        schema_parts: dict[Any, Any] = {}
        schema_parts[vol.Optional("friendly_name")] = cv.string
        schema_parts[vol.Required("autogenerate_entity_id_prefix", default=True)] = cv.boolean
        if show_entity_id_prefix_input:
            schema_parts[vol.Optional("entity_id_prefix", default="")] = vol.Any(None, str)
        schema = vol.Schema(schema_parts)

        schema_with_input = self.add_suggested_values_to_schema(schema, user_input)
        return self.async_show_form(
            step_id="friendly_name",
            data_schema=schema_with_input,
            errors=errors,
        )

    def _create_label_for_inverter(self, inverter: dict[str, Any]) -> str:
        result = ""
        if inverter[FRIENDLY_NAME]:
            result = f"{inverter[FRIENDLY_NAME]} - "
        result += f"{inverter[HOST]} ({inverter[MODBUS_SLAVE]})"
        return result

    def _inverter_data_to_dict(self, inverter: InverterData) -> dict[str, Any]:
        assert inverter.adapter is not None
        inverter_config = {
            ADAPTER_ID: inverter.adapter.adapter_id,
            INVERTER_BASE: inverter.inverter_base_model,
            INVERTER_MODEL: inverter.inverter_model,
            INVERTER_CONN: inverter.adapter.connection_type,
            MODBUS_SLAVE: inverter.modbus_slave,
            MODBUS_TYPE: inverter.inverter_protocol,
            HOST: inverter.host,
            ENTITY_ID_PREFIX: inverter.entity_id_prefix if inverter.entity_id_prefix else "",
            UNIQUE_ID_PREFIX: inverter.unique_id_prefix if inverter.unique_id_prefix else "",
            FRIENDLY_NAME: inverter.friendly_name if inverter.friendly_name else "",
        }
        return inverter_config

    def _dict_to_inverter_data(self, config: dict[str, Any]) -> InverterData:
        adapter = ADAPTERS[config[ADAPTER_ID]]
        inverter_data = InverterData(
            adapter_type=adapter.adapter_type,
            adapter=adapter,
            inverter_base_model=config[INVERTER_BASE],
            inverter_model=config[INVERTER_MODEL],
            modbus_slave=config[MODBUS_SLAVE],
            inverter_protocol=config[MODBUS_TYPE],
            host=config[HOST],
            entity_id_prefix=config[ENTITY_ID_PREFIX] if config[ENTITY_ID_PREFIX] else None,
            unique_id_prefix=config[UNIQUE_ID_PREFIX] if config[UNIQUE_ID_PREFIX] else None,
            friendly_name=config[FRIENDLY_NAME] if config[ENTITY_ID_PREFIX] else None,
        )
        return inverter_data


class ValidationFailedError(Exception):
    """Throw to cause a validation error to be shown"""

    def __init__(
        self,
        errors: dict[str, str],
        error_placeholders: dict[str, str] | None = None,
    ) -> None:
        self.errors = errors
        self.error_placeholders = error_placeholders
