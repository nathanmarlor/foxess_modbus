"""
Tests for adding and removing inverters on an existing config entry through the options flow.

No test here talks to a real inverter: ModbusClient is replaced by a mock (which records any write attempt), and
pytest-homeassistant-custom-component blocks all network sockets other than 127.0.0.1.
"""

import copy
import logging
import socket
import uuid
from collections.abc import AsyncGenerator
from collections.abc import Generator
from typing import Any
from unittest.mock import AsyncMock
from unittest.mock import MagicMock
from unittest.mock import patch

import pytest
from homeassistant import loader
from homeassistant.config_entries import ConfigEntryState
from homeassistant.config_entries import ConfigFlowResult
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry  # type: ignore[import-untyped]
from pytest_homeassistant_custom_component.common import async_test_home_assistant
from pytest_homeassistant_custom_component.common import flush_store

import custom_components.foxess_modbus as foxess_modbus
from custom_components.foxess_modbus.common.exceptions import AutoconnectFailedError
from custom_components.foxess_modbus.common.exceptions import UnsupportedInverterError
from custom_components.foxess_modbus.const import DOMAIN
from custom_components.foxess_modbus.const import INVERTERS
from custom_components.foxess_modbus.vendor.pymodbus import ConnectionException

# A representative config entry: an H3 Pro 30kW on an Elfin EW11
ENTRY_ID = "01J0000000000000000000TEST"
EXISTING_INVERTER_ID = "11111111-2222-4333-8444-555555555555"
EXISTING_INVERTER: dict[str, Any] = {
    "adapter_id": "elfin_ew11",
    "inverter_base": "H3_PRO",
    "inverter_model": "H3-Pro-30.0",
    "inverter_conn": "AUX",
    "modbus_slave": 247,
    "modbus_type": "tcp",
    "host": "192.0.2.10:502",
    "entity_id_prefix": "fox_h3_pro",
    "unique_id_prefix": "Fox H3 Pro",
    "friendly_name": "Fox H3 Pro",
}
ENTRY_DATA: dict[str, Any] = {
    INVERTERS: {EXISTING_INVERTER_ID: EXISTING_INVERTER},
    "save_time": "2024-11-02T10:15:00.000000+00:00",
}
# Non-default options, to show that they are preserved
ENTRY_OPTIONS: dict[str, Any] = {INVERTERS: {EXISTING_INVERTER_ID: {"poll_rate": 10, "round_sensor_values": True}}}

NEW_HOST = "192.0.2.20"
NEW_PORT = 502
NEW_FRIENDLY_NAME = "Fox H3 10kW"
NEW_INVERTER: dict[str, Any] = {
    "adapter_id": "elfin_ew11",
    "inverter_base": "H3",
    "inverter_model": "H3-10.0-E",
    "inverter_conn": "AUX",
    "modbus_slave": 247,
    "modbus_type": "tcp",
    "host": f"{NEW_HOST}:{NEW_PORT}",
    "entity_id_prefix": "fox_h3_10kw",
    "unique_id_prefix": NEW_FRIENDLY_NAME,
    "friendly_name": NEW_FRIENDLY_NAME,
}


# Releases up to 1.15.0 declare these as hard dependencies (later releases use after_dependencies). They pull in the
# recorder and frontend, which aren't available here, and setting up the integration doesn't use them.
_DEPENDENCIES_TO_SKIP = {"energy", "integration", "logbook"}


@pytest.fixture(autouse=True)
def fail_on_logged_errors(caplog: pytest.LogCaptureFixture) -> Generator[None]:
    """Errors logged by HA (e.g. from overlapping reloads) don't fail a test by themselves, so check for them"""
    yield
    errors = [
        r
        for r in caplog.get_records("call")
        if r.levelno >= logging.ERROR
        # HA reports deprecated API use by an integration as a warning from the frame helper
        or (r.name == "homeassistant.helpers.frame" and "foxess_modbus" in r.getMessage())
    ]
    assert not errors, [f"{r.name}: {r.getMessage()}" for r in errors]


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(hass: HomeAssistant, enable_custom_integrations: None) -> None:  # noqa: ARG001
    hass.config.components.update(_DEPENDENCIES_TO_SKIP)


class FakeModbusClients:
    """Replaces ModbusClient in __init__.py: answers every read with zeros, and records writes"""

    def __init__(self) -> None:
        self.created: list[tuple[str, dict[str, Any], MagicMock]] = []

    def __call__(self, _hass: HomeAssistant, protocol: str, _adapter: Any, params: dict[str, Any]) -> MagicMock:
        client = MagicMock()
        client.read_registers = AsyncMock(side_effect=lambda _start, count, *_args, **_kwargs: [0] * count)
        client.write_registers = AsyncMock()
        client.close = AsyncMock()
        self.created.append((protocol, params, client))
        return client

    @property
    def write_calls(self) -> list[Any]:
        return [call for _, _, client in self.created for call in client.write_registers.call_args_list]


@pytest.fixture
def fake_clients() -> Generator[FakeModbusClients]:
    fake = FakeModbusClients()
    with patch("custom_components.foxess_modbus.ModbusClient", side_effect=fake):
        yield fake


@pytest.fixture
def autodetect() -> Generator[AsyncMock]:
    """Mocks inverter auto-detection in the flow, so the flow never opens a connection"""
    with (
        patch("custom_components.foxess_modbus.flow.adapter_flow_segment.ModbusClient") as client_cls,
        patch(
            "custom_components.foxess_modbus.flow.adapter_flow_segment.ModbusController.autodetect",
            new_callable=AsyncMock,
            return_value=("H3", "H3-10.0-E"),
        ) as mock,
    ):
        mock.client_cls = client_cls
        yield mock


def _make_entry(options: dict[str, Any] | None = None) -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        entry_id=ENTRY_ID,
        unique_id=DOMAIN,
        title="FoxESS - Modbus",
        version=7,
        data=copy.deepcopy(ENTRY_DATA),
        options=copy.deepcopy(ENTRY_OPTIONS if options is None else options),
    )


@pytest.fixture
async def loaded_entry(
    hass: HomeAssistant,
    fake_clients: FakeModbusClients,  # noqa: ARG001 - must be active before the entry is set up
) -> AsyncGenerator[MockConfigEntry]:
    entry = _make_entry()
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    yield entry
    await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()


# (platform domain, unique_id) -> (registry entry id, entity_id, device_id)
Snapshot = dict[tuple[str, str], tuple[str, str, str | None]]


def _entity_snapshot(hass: HomeAssistant, entry_id: str) -> Snapshot:
    """(platform domain, unique_id) -> (registry entry id, entity_id, device_id)

    Unique IDs are only unique per platform: e.g. sensor.x_max_soc and number.x_max_soc share one.
    """
    registry = er.async_get(hass)
    snapshot = {
        (e.domain, e.unique_id): (e.id, e.entity_id, e.device_id)
        for e in er.async_entries_for_config_entry(registry, entry_id)
    }
    assert len(snapshot) == len(er.async_entries_for_config_entry(registry, entry_id))
    return snapshot


async def _start_add_inverter(hass: HomeAssistant, entry_id: str) -> ConfigFlowResult:
    """Go from the options menu to the TCP adapter form for an Elfin EW11"""
    result: ConfigFlowResult = await hass.config_entries.options.async_init(entry_id)
    assert result["type"] is FlowResultType.MENU
    assert result["step_id"] == "init"
    assert result["menu_options"] == ["select_inverter", "add_inverter"]

    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "add_inverter"})
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "select_adapter_type"

    result = await hass.config_entries.options.async_configure(result["flow_id"], {"adapter_type": "network"})
    assert result["step_id"] == "select_adapter_model"

    result = await hass.config_entries.options.async_configure(result["flow_id"], {"adapter_model": "elfin_ew11"})
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "tcp_adapter"
    return result


def _tcp_input(result: ConfigFlowResult, host: str, port: int = 502, slave: int = 247) -> dict[str, Any]:
    # The protocol field's key depends on whether the adapter has a recommended protocol
    assert result["data_schema"] is not None
    keys = {str(k) for k in result["data_schema"].schema}
    protocol_key = "protocol_with_recommendation" if "protocol_with_recommendation" in keys else "protocol"
    return {protocol_key: "tcp", "adapter_host": host, "adapter_port": port, "modbus_slave": slave}


async def _add_new_inverter(hass: HomeAssistant, entry_id: str, friendly_name: str = NEW_FRIENDLY_NAME) -> Any:
    result = await _start_add_inverter(hass, entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], _tcp_input(result, NEW_HOST))
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "friendly_name"
    return await hass.config_entries.options.async_configure(
        result["flow_id"], {"friendly_name": friendly_name, "autogenerate_entity_id_prefix": True}
    )


def _assert_existing_unchanged(entry: MockConfigEntry, expected_options: dict[str, Any] = ENTRY_OPTIONS) -> None:
    assert entry.entry_id == ENTRY_ID
    assert entry.version == 7
    assert entry.unique_id == DOMAIN
    assert entry.data[INVERTERS][EXISTING_INVERTER_ID] == EXISTING_INVERTER
    assert entry.data["save_time"] == ENTRY_DATA["save_time"]
    assert dict(entry.options) == expected_options


def _new_inverter_id(entry: MockConfigEntry) -> str:
    (new_id,) = set(entry.data[INVERTERS]) - {EXISTING_INVERTER_ID}
    return str(new_id)


# --- Sanity checks on the test environment ---


@pytest.mark.filterwarnings("ignore:A test tried to use socket")
def test_network_access_is_blocked() -> None:
    """Belt and braces: the test environment must not be able to reach the production inverters"""
    with pytest.raises(Exception, match="(?i)socket") as exc_info:
        socket.create_connection(("192.0.2.10", 502), timeout=1)
    # Newer test harnesses also record every blocked attempt and fail the test for it. This attempt is deliberate.
    recorded = getattr(type(exc_info.value), "instances", None)
    if isinstance(recorded, list) and exc_info.value in recorded:
        recorded.remove(exc_info.value)


# --- Menu ---


async def test_options_menu_offers_add_inverter(hass: HomeAssistant, loaded_entry: MockConfigEntry) -> None:
    result = await hass.config_entries.options.async_init(loaded_entry.entry_id)
    assert result["type"] is FlowResultType.MENU
    assert result["menu_options"] == ["select_inverter", "add_inverter"]


async def test_configure_existing_single_inverter_unchanged(hass: HomeAssistant, loaded_entry: MockConfigEntry) -> None:
    """With one inverter, 'configure existing' still goes straight to that inverter's settings"""
    result = await hass.config_entries.options.async_init(loaded_entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "select_inverter"})
    assert result["type"] is FlowResultType.MENU
    assert result["step_id"] == "inverter_options_category"
    hass.config_entries.options.async_abort(result["flow_id"])
    _assert_existing_unchanged(loaded_entry)


# --- Happy path ---


async def test_add_inverter_preserves_existing_and_sets_up_new(
    hass: HomeAssistant,
    loaded_entry: MockConfigEntry,
    fake_clients: FakeModbusClients,
    autodetect: AsyncMock,
) -> None:
    before_entities = _entity_snapshot(hass, ENTRY_ID)
    assert before_entities, "expected the existing inverter to have created entities"
    device_registry = dr.async_get(hass)
    before_devices = {d.id: d.identifiers for d in dr.async_entries_for_config_entry(device_registry, ENTRY_ID)}
    assert len(before_devices) == 1
    fake_clients.created.clear()

    result = await _add_new_inverter(hass, ENTRY_ID)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()

    # The flow only probed the new adapter
    autodetect.assert_awaited_once()
    assert autodetect.client_cls.call_args.args[1] == "tcp"
    assert autodetect.client_cls.call_args.args[3] == {"host": NEW_HOST, "port": NEW_PORT}

    # Same config entry, existing inverter and options untouched
    entry = hass.config_entries.async_get_entry(ENTRY_ID)
    assert entry is loaded_entry
    assert entry.state is ConfigEntryState.LOADED
    _assert_existing_unchanged(entry)

    # New inverter appended with a fresh UUID
    assert len(entry.data[INVERTERS]) == 2
    new_id = _new_inverter_id(entry)
    assert new_id != EXISTING_INVERTER_ID
    assert uuid.UUID(new_id).version == 4
    assert entry.data[INVERTERS][new_id] == NEW_INVERTER
    assert new_id not in entry.options.get(INVERTERS, {})

    # Existing entities: same registry entries, same entity IDs and unique IDs, same device
    after_entities = _entity_snapshot(hass, ENTRY_ID)
    for key, value in before_entities.items():
        assert after_entities[key] == value
    assert all(uid.startswith("foxess_modbus_Fox H3 Pro_") for _, uid in before_entities)
    # (Most entity IDs start with the prefix; a few, e.g. sensor.pv_power_fox_h3_pro, end with it)
    assert all("fox_h3_pro" in eid for _, eid, _ in before_entities.values())

    # New entities are all prefixed for the new inverter, and don't collide
    new_entities = {key: v for key, v in after_entities.items() if key not in before_entities}
    assert new_entities
    assert all(uid.startswith(f"foxess_modbus_{NEW_FRIENDLY_NAME}_") for _, uid in new_entities)
    assert all("fox_h3_10kw" in eid and "fox_h3_pro" not in eid for _, eid, _ in new_entities.values())
    assert len({eid for _, eid, _ in after_entities.values()}) == len(after_entities)

    after_devices = {d.id: d.identifiers for d in dr.async_entries_for_config_entry(device_registry, ENTRY_ID)}
    assert len(after_devices) == 2
    for device_id, identifiers in before_devices.items():
        assert after_devices[device_id] == identifiers

    # After the reload, each inverter has its own Modbus TCP connection
    assert sorted((protocol, params["host"], params["port"]) for protocol, params, _ in fake_clients.created) == [
        ("tcp", "192.0.2.10", 502),
        ("tcp", NEW_HOST, NEW_PORT),
    ]

    # Nothing was written to either (fake) inverter
    assert fake_clients.write_calls == []


@pytest.mark.usefixtures("fake_clients", "autodetect")
async def test_add_inverter_without_existing_options(hass: HomeAssistant) -> None:
    entry = _make_entry(options={})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    result = await _add_new_inverter(hass, ENTRY_ID)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()

    _assert_existing_unchanged(entry, expected_options={})
    assert entry.data[INVERTERS][_new_inverter_id(entry)] == NEW_INVERTER

    await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()


@pytest.mark.usefixtures("autodetect")
async def test_add_inverter_reloads_exactly_once(hass: HomeAssistant, loaded_entry: MockConfigEntry) -> None:
    # The integration's update listener (async_reload_entry) calls the module-level async_setup_entry
    real_setup = foxess_modbus.async_setup_entry
    with patch.object(foxess_modbus, "async_setup_entry", AsyncMock(side_effect=real_setup)) as setup:
        result = await _add_new_inverter(hass, ENTRY_ID)
        assert result["type"] is FlowResultType.CREATE_ENTRY
        await hass.async_block_till_done()
    assert setup.await_count == 1
    assert loaded_entry.state is ConfigEntryState.LOADED


# --- Validation ---


async def test_duplicate_connection_rejected_without_connecting(
    hass: HomeAssistant, loaded_entry: MockConfigEntry, autodetect: AsyncMock
) -> None:
    result = await _start_add_inverter(hass, ENTRY_ID)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], _tcp_input(result, "192.0.2.10", 502, 247)
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "tcp_adapter"
    assert result["errors"] == {"base": "duplicate_connection_details"}
    autodetect.assert_not_awaited()
    hass.config_entries.options.async_abort(result["flow_id"])
    _assert_existing_unchanged(loaded_entry)
    assert list(loaded_entry.data[INVERTERS]) == [EXISTING_INVERTER_ID]


@pytest.mark.usefixtures("fake_clients")
async def test_duplicate_connection_detection_uses_options_overrides(
    hass: HomeAssistant, autodetect: AsyncMock
) -> None:
    """If the user moved the existing inverter via 'Network settings', the new address is the one that's taken"""
    options = copy.deepcopy(ENTRY_OPTIONS)
    options[INVERTERS][EXISTING_INVERTER_ID]["host"] = "192.0.2.11:502"
    entry = _make_entry(options=options)
    entry.add_to_hass(hass)

    result = await _start_add_inverter(hass, ENTRY_ID)
    result = await hass.config_entries.options.async_configure(result["flow_id"], _tcp_input(result, "192.0.2.11"))
    assert result["errors"] == {"base": "duplicate_connection_details"}
    autodetect.assert_not_awaited()
    hass.config_entries.options.async_abort(result["flow_id"])


@pytest.mark.usefixtures("autodetect")
async def test_same_adapter_different_slave_allowed(hass: HomeAssistant, loaded_entry: MockConfigEntry) -> None:
    """Two inverters on one RS485 bus share an adapter but have different slave IDs: that is valid"""
    result = await _start_add_inverter(hass, ENTRY_ID)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], _tcp_input(result, "192.0.2.10", 502, 248)
    )
    assert result["step_id"] == "friendly_name"
    hass.config_entries.options.async_abort(result["flow_id"])
    _assert_existing_unchanged(loaded_entry)


@pytest.mark.parametrize("host", ["192.0.2.20:502", "bad host", "http://192.0.2.20", ""])
async def test_invalid_hostname_rejected(
    hass: HomeAssistant, loaded_entry: MockConfigEntry, autodetect: AsyncMock, host: str
) -> None:
    result = await _start_add_inverter(hass, ENTRY_ID)
    result = await hass.config_entries.options.async_configure(result["flow_id"], _tcp_input(result, host))
    assert result["step_id"] == "tcp_adapter"
    assert result["errors"] == {"base": "invalid_hostname"}
    autodetect.assert_not_awaited()
    hass.config_entries.options.async_abort(result["flow_id"])
    _assert_existing_unchanged(loaded_entry)


def _autoconnect_failed(cause: Exception) -> AutoconnectFailedError:
    error = AutoconnectFailedError([])
    error.__cause__ = cause
    return error


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (_autoconnect_failed(ConnectionException("timed out")), "unable_to_connect_to_adapter"),
        (_autoconnect_failed(RuntimeError("boom")), "other_adapter_error"),
        (UnsupportedInverterError("XYZ-1"), "inverter_model_not_supported"),
    ],
)
async def test_unreachable_or_unsupported_inverter_rejected(
    hass: HomeAssistant, loaded_entry: MockConfigEntry, autodetect: AsyncMock, error: Exception, expected: str
) -> None:
    autodetect.side_effect = error

    result = await _start_add_inverter(hass, ENTRY_ID)
    result = await hass.config_entries.options.async_configure(result["flow_id"], _tcp_input(result, NEW_HOST))
    assert result["step_id"] == "tcp_adapter"
    assert result["errors"] == {"base": expected}
    hass.config_entries.options.async_abort(result["flow_id"])
    _assert_existing_unchanged(loaded_entry)
    assert list(loaded_entry.data[INVERTERS]) == [EXISTING_INVERTER_ID]


async def _go_to_friendly_name(hass: HomeAssistant) -> ConfigFlowResult:
    result = await _start_add_inverter(hass, ENTRY_ID)
    result = await hass.config_entries.options.async_configure(result["flow_id"], _tcp_input(result, NEW_HOST))
    assert result["step_id"] == "friendly_name"
    return result


@pytest.mark.parametrize(
    ("user_input", "errors"),
    [
        # Same friendly name as the existing inverter
        (
            {"friendly_name": "Fox H3 Pro", "autogenerate_entity_id_prefix": True},
            {"friendly_name": "duplicate_friendly_name"},
        ),
        # Different name, but it slugifies to the existing entity ID prefix
        (
            {"friendly_name": "Fox H3 Pro!", "autogenerate_entity_id_prefix": True},
            {"entity_id_prefix": "unable_to_generate_entity_id_prefix"},
        ),
        # Manually entered duplicate prefix (the prefix box appears after unticking auto-generate)
        (
            {"friendly_name": "Other", "autogenerate_entity_id_prefix": False, "entity_id_prefix": "fox_h3_pro"},
            {"entity_id_prefix": "duplicate_entity_id_prefix"},
        ),
        # Manually entered invalid prefix
        (
            {"friendly_name": "Other", "autogenerate_entity_id_prefix": False, "entity_id_prefix": "Fox H3"},
            {"entity_id_prefix": "invalid_entity_id_prefix"},
        ),
    ],
)
@pytest.mark.usefixtures("autodetect")
async def test_clashing_names_rejected(
    hass: HomeAssistant, loaded_entry: MockConfigEntry, user_input: dict[str, Any], errors: dict[str, str]
) -> None:
    result = await _go_to_friendly_name(hass)
    if "entity_id_prefix" in user_input:
        # First submission just reveals the entity ID prefix box
        first_input = {k: v for k, v in user_input.items() if k != "entity_id_prefix"}
        result = await hass.config_entries.options.async_configure(result["flow_id"], first_input)
        assert result["step_id"] == "friendly_name"
        assert not result["errors"]
    result = await hass.config_entries.options.async_configure(result["flow_id"], user_input)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "friendly_name"
    assert result["errors"] == errors
    hass.config_entries.options.async_abort(result["flow_id"])
    _assert_existing_unchanged(loaded_entry)
    assert list(loaded_entry.data[INVERTERS]) == [EXISTING_INVERTER_ID]


@pytest.mark.usefixtures("autodetect")
async def test_blank_name_rejected_when_existing_inverter_is_unnamed(hass: HomeAssistant) -> None:
    """A single-inverter install often has no friendly name / prefix. A second unnamed inverter would collide."""
    data = copy.deepcopy(ENTRY_DATA)
    data[INVERTERS][EXISTING_INVERTER_ID].update({"entity_id_prefix": "", "unique_id_prefix": "", "friendly_name": ""})
    entry = MockConfigEntry(domain=DOMAIN, entry_id=ENTRY_ID, unique_id=DOMAIN, version=7, data=data, options={})
    entry.add_to_hass(hass)

    result = await _go_to_friendly_name(hass)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"friendly_name": "", "autogenerate_entity_id_prefix": True}
    )
    assert result["errors"] == {"friendly_name": "duplicate_friendly_name"}
    hass.config_entries.options.async_abort(result["flow_id"])
    assert entry.data == data


@pytest.mark.usefixtures("autodetect")
async def test_unique_id_prefix_clash_rejected(hass: HomeAssistant) -> None:
    """Migrated configs can have a unique ID prefix that differs from the friendly name; it must still not clash"""
    data = copy.deepcopy(ENTRY_DATA)
    data[INVERTERS][EXISTING_INVERTER_ID].update({"unique_id_prefix": "Legacy Name"})
    entry = MockConfigEntry(domain=DOMAIN, entry_id=ENTRY_ID, unique_id=DOMAIN, version=7, data=data, options={})
    entry.add_to_hass(hass)

    result = await _go_to_friendly_name(hass)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"friendly_name": "Legacy Name", "autogenerate_entity_id_prefix": True}
    )
    assert result["errors"] == {"friendly_name": "duplicate_friendly_name"}
    hass.config_entries.options.async_abort(result["flow_id"])


@pytest.mark.usefixtures("autodetect")
async def test_abandoned_flow_changes_nothing(hass: HomeAssistant, loaded_entry: MockConfigEntry) -> None:
    before_entities = _entity_snapshot(hass, ENTRY_ID)
    result = await _go_to_friendly_name(hass)
    hass.config_entries.options.async_abort(result["flow_id"])
    await hass.async_block_till_done()
    _assert_existing_unchanged(loaded_entry)
    assert list(loaded_entry.data[INVERTERS]) == [EXISTING_INVERTER_ID]
    assert _entity_snapshot(hass, ENTRY_ID) == before_entities


# --- Reload / restart ---


@pytest.mark.usefixtures("autodetect")
async def test_reload_does_not_modify_configuration(hass: HomeAssistant, loaded_entry: MockConfigEntry) -> None:
    result = await _add_new_inverter(hass, ENTRY_ID)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()

    data_before = copy.deepcopy(dict(loaded_entry.data))
    options_before = copy.deepcopy(dict(loaded_entry.options))
    entities_before = _entity_snapshot(hass, ENTRY_ID)

    for _ in range(2):
        assert await hass.config_entries.async_reload(ENTRY_ID)
        await hass.async_block_till_done()
        assert loaded_entry.state is ConfigEntryState.LOADED

    assert dict(loaded_entry.data) == data_before
    assert dict(loaded_entry.options) == options_before
    assert _entity_snapshot(hass, ENTRY_ID) == entities_before


@pytest.mark.usefixtures("autodetect")
async def test_configuration_persists_across_restart(
    hass: HomeAssistant, hass_storage: dict[str, Any], loaded_entry: MockConfigEntry, fake_clients: FakeModbusClients
) -> None:
    result = await _add_new_inverter(hass, ENTRY_ID)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    new_id = _new_inverter_id(loaded_entry)
    entities_before = {key: eid for key, (_, eid, _) in _entity_snapshot(hass, ENTRY_ID).items()}

    # Write everything that HA would persist on shutdown
    await flush_store(hass.config_entries._store)  # noqa: SLF001
    await flush_store(er.async_get(hass)._store)  # noqa: SLF001
    await flush_store(dr.async_get(hass)._store)  # noqa: SLF001

    (stored,) = [e for e in hass_storage["core.config_entries"]["data"]["entries"] if e["domain"] == DOMAIN]
    assert stored["entry_id"] == ENTRY_ID
    assert stored["version"] == 7
    assert stored["data"][INVERTERS][EXISTING_INVERTER_ID] == EXISTING_INVERTER
    assert stored["data"][INVERTERS][new_id] == NEW_INVERTER
    assert stored["options"] == ENTRY_OPTIONS

    # "Restart": boot a second Home Assistant which loads config entries and registries from that storage
    async with async_test_home_assistant(load_registries=False) as hass2:
        hass2.data.pop(loader.DATA_CUSTOM_COMPONENTS)
        hass2.config.components.update(_DEPENDENCIES_TO_SKIP)
        if hasattr(dr, "async_setup"):  # HA 2026.9+ creates the device registry separately from loading it
            dr.async_setup(hass2)
        await dr.async_load(hass2)
        await er.async_load(hass2)
        await hass2.config_entries.async_initialize()

        entry2 = hass2.config_entries.async_get_entry(ENTRY_ID)
        assert entry2 is not None
        assert entry2.data[INVERTERS][EXISTING_INVERTER_ID] == EXISTING_INVERTER
        assert entry2.data[INVERTERS][new_id] == NEW_INVERTER
        assert dict(entry2.options) == ENTRY_OPTIONS

        assert await hass2.config_entries.async_setup(ENTRY_ID)
        await hass2.async_block_till_done()
        assert entry2.state is ConfigEntryState.LOADED

        entities_after = {key: eid for key, (_, eid, _) in _entity_snapshot(hass2, ENTRY_ID).items()}
        assert entities_after == entities_before

        assert await hass2.config_entries.async_unload(ENTRY_ID)
        await hass2.async_block_till_done()
        await hass2.async_stop(force=True)

    assert fake_clients.write_calls == []


# --- The initial config flow shares the friendly name step: make sure it still behaves as before ---


async def test_initial_config_flow_with_two_inverters_unchanged(hass: HomeAssistant, autodetect: AsyncMock) -> None:
    autodetect.side_effect = [("H3_PRO", "H3-Pro-30.0"), ("H3", "H3-10.0-E")]

    async def add_inverter(result: ConfigFlowResult, host: str, friendly_name: str) -> ConfigFlowResult:
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"adapter_type": "network"})
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"adapter_model": "elfin_ew11"})
        result = await hass.config_entries.flow.async_configure(result["flow_id"], _tcp_input(result, host))
        assert result["step_id"] == "friendly_name"
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"friendly_name": friendly_name, "autogenerate_entity_id_prefix": True}
        )
        assert result["type"] is FlowResultType.MENU
        assert result["step_id"] == "add_another_inverter"
        return result

    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    assert result["step_id"] == "select_adapter_type"
    result = await add_inverter(result, "192.0.2.10", "Fox H3 Pro")
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "select_adapter_type"})

    # A second inverter on the same connection, or with the same name, is rejected as before
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"adapter_type": "network"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"adapter_model": "elfin_ew11"})
    dup = await hass.config_entries.flow.async_configure(result["flow_id"], _tcp_input(result, "192.0.2.10"))
    assert dup["errors"] == {"base": "duplicate_connection_details"}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], _tcp_input(result, NEW_HOST))
    dup = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"friendly_name": "Fox H3 Pro", "autogenerate_entity_id_prefix": True}
    )
    assert dup["errors"] == {"friendly_name": "duplicate_friendly_name"}
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"friendly_name": NEW_FRIENDLY_NAME, "autogenerate_entity_id_prefix": True}
    )
    assert result["step_id"] == "add_another_inverter"

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "energy"})
    with patch("custom_components.foxess_modbus.async_setup_entry", AsyncMock(return_value=True)):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"energy_dashboard": False})
        await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY

    inverters = sorted(result["data"][INVERTERS].values(), key=lambda x: x["friendly_name"])
    assert inverters == [NEW_INVERTER, EXISTING_INVERTER]


@pytest.mark.usefixtures("autodetect")
async def test_initial_config_flow_single_unnamed_inverter_unchanged(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"adapter_type": "network"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"adapter_model": "elfin_ew11"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], _tcp_input(result, NEW_HOST))
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"autogenerate_entity_id_prefix": True})
    assert result["step_id"] == "add_another_inverter"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"next_step_id": "energy"})
    with patch("custom_components.foxess_modbus.async_setup_entry", AsyncMock(return_value=True)):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"energy_dashboard": False})
        await hass.async_block_till_done()
    (inverter,) = result["data"][INVERTERS].values()
    assert (inverter["friendly_name"], inverter["entity_id_prefix"], inverter["unique_id_prefix"]) == ("", "", "")


# --- Removing an inverter ---

SECOND_INVERTER_ID = "8d2f6c1e-5b7a-4c3d-9e0f-1a2b3c4d5e6f"
NEW_INVERTER_OPTIONS: dict[str, Any] = {"poll_rate": 15}


def _two_inverter_entry() -> MockConfigEntry:
    data = copy.deepcopy(ENTRY_DATA)
    data[INVERTERS][SECOND_INVERTER_ID] = copy.deepcopy(NEW_INVERTER)
    options = copy.deepcopy(ENTRY_OPTIONS)
    options[INVERTERS][SECOND_INVERTER_ID] = copy.deepcopy(NEW_INVERTER_OPTIONS)
    return MockConfigEntry(
        domain=DOMAIN,
        entry_id=ENTRY_ID,
        unique_id=DOMAIN,
        title="FoxESS - Modbus",
        version=7,
        data=data,
        options=options,
    )


@pytest.fixture
async def two_inverter_entry(
    hass: HomeAssistant,
    fake_clients: FakeModbusClients,  # noqa: ARG001 - must be active before the entry is set up
) -> AsyncGenerator[MockConfigEntry]:
    entry = _two_inverter_entry()
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    yield entry
    await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()


def _split_by_inverter(snapshot: Snapshot) -> tuple[Snapshot, Snapshot]:
    pro = {k: v for k, v in snapshot.items() if k[1].startswith("foxess_modbus_Fox H3 Pro_")}
    ten = {k: v for k, v in snapshot.items() if k[1].startswith(f"foxess_modbus_{NEW_FRIENDLY_NAME}_")}
    assert len(pro) + len(ten) == len(snapshot)
    return pro, ten


async def _start_remove(hass: HomeAssistant, inverter_id: str) -> ConfigFlowResult:
    result: ConfigFlowResult = await hass.config_entries.options.async_init(ENTRY_ID)
    assert result["menu_options"] == ["select_inverter", "add_inverter", "remove_inverter"]
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "remove_inverter"})
    assert result["step_id"] == "remove_inverter"
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"inverter": inverter_id})
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "remove_inverter_confirm"
    return result


async def test_remove_not_offered_with_one_inverter(hass: HomeAssistant, loaded_entry: MockConfigEntry) -> None:
    result = await hass.config_entries.options.async_init(loaded_entry.entry_id)
    assert "remove_inverter" not in result["menu_options"]


@pytest.mark.parametrize(
    ("remove_id", "keep_id", "keep_inverter", "keep_options", "keep_prefix"),
    [
        (
            SECOND_INVERTER_ID,
            EXISTING_INVERTER_ID,
            EXISTING_INVERTER,
            ENTRY_OPTIONS[INVERTERS][EXISTING_INVERTER_ID],
            "pro",
        ),
        (EXISTING_INVERTER_ID, SECOND_INVERTER_ID, NEW_INVERTER, NEW_INVERTER_OPTIONS, "ten"),
    ],
)
async def test_remove_inverter_leaves_other_untouched(
    hass: HomeAssistant,
    hass_storage: dict[str, Any],
    two_inverter_entry: MockConfigEntry,
    fake_clients: FakeModbusClients,
    remove_id: str,
    keep_id: str,
    keep_inverter: dict[str, Any],
    keep_options: dict[str, Any],
    keep_prefix: str,
) -> None:
    pro, ten = _split_by_inverter(_entity_snapshot(hass, ENTRY_ID))
    keep_entities, remove_entities = (pro, ten) if keep_prefix == "pro" else (ten, pro)
    device_registry = dr.async_get(hass)
    assert len(dr.async_entries_for_config_entry(device_registry, ENTRY_ID)) == 2
    keep_device_ids = {v[2] for v in keep_entities.values()}
    fake_clients.created.clear()

    real_setup = foxess_modbus.async_setup_entry
    setup_patch = patch.object(foxess_modbus, "async_setup_entry", AsyncMock(side_effect=real_setup))
    setup = setup_patch.start()
    result = await _start_remove(hass, remove_id)
    placeholders = result["description_placeholders"]
    assert placeholders is not None
    assert placeholders["entity_count"] == str(len(remove_entities))
    assert placeholders["device_count"] == "1"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"confirm": True, "remove_entities": True}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    setup_patch.stop()
    assert setup.await_count == 1, "removing an inverter must reload exactly once"

    entry = two_inverter_entry
    assert entry.state is ConfigEntryState.LOADED
    assert entry.entry_id == ENTRY_ID
    assert entry.data[INVERTERS] == {keep_id: keep_inverter}
    assert entry.data["save_time"] == ENTRY_DATA["save_time"]
    assert dict(entry.options) == {INVERTERS: {keep_id: keep_options}}

    # The remaining inverter's entities and device are exactly as they were; the removed one's are gone
    assert _entity_snapshot(hass, ENTRY_ID) == keep_entities
    assert {d.id for d in dr.async_entries_for_config_entry(device_registry, ENTRY_ID)} == keep_device_ids

    # Only the remaining inverter is connected after the reload, and nothing was written
    assert len({(p["host"], p["port"]) for _, p, _ in fake_clients.created}) == 1
    assert f"{fake_clients.created[-1][1]['host']}:{fake_clients.created[-1][1]['port']}" == keep_inverter["host"]
    assert fake_clients.write_calls == []

    # And it's persisted
    await flush_store(hass.config_entries._store)  # noqa: SLF001
    (stored,) = [e for e in hass_storage["core.config_entries"]["data"]["entries"] if e["domain"] == DOMAIN]
    assert stored["data"][INVERTERS] == {keep_id: keep_inverter}


async def test_remove_keeping_entities_then_re_add_restores_them(
    hass: HomeAssistant, two_inverter_entry: MockConfigEntry, autodetect: AsyncMock
) -> None:
    """Rollback path: keep the entities when removing, then add the inverter again with the same name"""
    pro, ten = _split_by_inverter(_entity_snapshot(hass, ENTRY_ID))

    result = await _start_remove(hass, SECOND_INVERTER_ID)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"confirm": True, "remove_entities": False}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert list(two_inverter_entry.data[INVERTERS]) == [EXISTING_INVERTER_ID]
    # Entities stay in the registry (no longer provided), with the same registry IDs
    assert _entity_snapshot(hass, ENTRY_ID) == {**pro, **ten}

    result = await _add_new_inverter(hass, ENTRY_ID)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    autodetect.assert_awaited_once()
    # Same registry entries, entity IDs and devices as before the removal
    assert _entity_snapshot(hass, ENTRY_ID) == {**pro, **ten}
    assert two_inverter_entry.data[INVERTERS][EXISTING_INVERTER_ID] == EXISTING_INVERTER


async def test_remove_requires_confirmation(hass: HomeAssistant, two_inverter_entry: MockConfigEntry) -> None:
    before = (copy.deepcopy(dict(two_inverter_entry.data)), copy.deepcopy(dict(two_inverter_entry.options)))
    entities = _entity_snapshot(hass, ENTRY_ID)

    result = await _start_remove(hass, SECOND_INVERTER_ID)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"confirm": False, "remove_entities": True}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"confirm": "confirm_required"}
    hass.config_entries.options.async_abort(result["flow_id"])
    await hass.async_block_till_done()

    assert (dict(two_inverter_entry.data), dict(two_inverter_entry.options)) == before
    assert _entity_snapshot(hass, ENTRY_ID) == entities


async def test_remove_does_not_touch_registry_when_inverters_are_ambiguous(
    hass: HomeAssistant,
    fake_clients: FakeModbusClients,  # noqa: ARG001
) -> None:
    """Hand-edited config: two inverters share a friendly name, so their devices can't be safely told apart"""
    template = _two_inverter_entry()
    data = copy.deepcopy(dict(template.data))
    data[INVERTERS][SECOND_INVERTER_ID]["friendly_name"] = "Fox H3 Pro"
    entry = MockConfigEntry(
        domain=DOMAIN, entry_id=ENTRY_ID, unique_id=DOMAIN, version=7, data=data, options=dict(template.options)
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(ENTRY_ID)
    await hass.async_block_till_done()
    before = _entity_snapshot(hass, ENTRY_ID)
    devices_before = {d.id for d in dr.async_entries_for_config_entry(dr.async_get(hass), ENTRY_ID)}
    assert len(devices_before) == 2

    result = await _start_remove(hass, SECOND_INVERTER_ID)
    placeholders = result["description_placeholders"]
    assert placeholders is not None
    assert placeholders["entity_count"] == "0"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"confirm": True, "remove_entities": True}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()

    # The config is updated, but no registry entry was deleted for either inverter
    assert entry.data[INVERTERS] == {EXISTING_INVERTER_ID: EXISTING_INVERTER}
    assert _entity_snapshot(hass, ENTRY_ID) == before
    assert {d.id for d in dr.async_entries_for_config_entry(dr.async_get(hass), ENTRY_ID)} == devices_before

    await hass.config_entries.async_unload(ENTRY_ID)
    await hass.async_block_till_done()


async def test_options_left_over_for_unknown_inverter_are_ignored(hass: HomeAssistant, autodetect: AsyncMock) -> None:
    """Options for an inverter ID that isn't in the entry's data mustn't break adding (or removing) inverters"""
    options = copy.deepcopy(ENTRY_OPTIONS)
    options[INVERTERS]["99999999-0000-4000-8000-000000000000"] = {"poll_rate": 5}
    entry = MockConfigEntry(
        domain=DOMAIN, entry_id=ENTRY_ID, unique_id=DOMAIN, version=7, data=copy.deepcopy(ENTRY_DATA), options=options
    )
    entry.add_to_hass(hass)

    result = await _add_new_inverter(hass, ENTRY_ID)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    autodetect.assert_awaited_once()
    assert entry.data[INVERTERS][EXISTING_INVERTER_ID] == EXISTING_INVERTER
    assert dict(entry.options) == options


# --- Review follow-ups: restore policy, discarded settings, registry customisations and shared devices ---


def _inverter_select_values(result: ConfigFlowResult) -> list[str]:
    assert result["data_schema"] is not None
    for key, value in result["data_schema"].schema.items():
        if str(key) == "inverter":
            return [option["value"] for option in value.config["options"]]
    raise AssertionError("no inverter selector")


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def _remove(hass: HomeAssistant, inverter_id: str, *, remove_entities: bool) -> dict[str, str]:
    """Remove an inverter through the options flow; returns the confirmation screen's placeholders"""
    result = await _start_remove(hass, inverter_id)
    placeholders = result["description_placeholders"]
    assert placeholders is not None
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"confirm": True, "remove_entities": remove_entities}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    return dict(placeholders)


@pytest.mark.usefixtures("two_inverter_entry")
async def test_remove_confirmation_names_reattach_name(hass: HomeAssistant) -> None:
    result = await _start_remove(hass, SECOND_INVERTER_ID)
    assert result["description_placeholders"] is not None
    assert result["description_placeholders"]["reattach_name"] == NEW_FRIENDLY_NAME
    hass.config_entries.options.async_abort(result["flow_id"])


@pytest.mark.usefixtures("fake_clients", "autodetect")
@pytest.mark.parametrize("reenter_name", ["Garage", "Legacy Name"])
async def test_reattach_policy_with_legacy_unique_id_prefix(hass: HomeAssistant, reenter_name: str) -> None:
    """
    A migrated inverter can have a unique ID prefix ("Legacy Name") that differs from its friendly name ("Garage").
    Kept entities only re-attach when the name entered on re-adding equals the unique ID prefix, which the removal
    confirmation screen states. Re-entering the old friendly name creates new entities instead.
    """
    entry = _two_inverter_entry()
    entry.data[INVERTERS][SECOND_INVERTER_ID].update(
        {"friendly_name": "Garage", "unique_id_prefix": "Legacy Name", "entity_id_prefix": "garage"}
    )
    await _setup(hass, entry)
    before = _entity_snapshot(hass, ENTRY_ID)
    legacy = {k: v for k, v in before.items() if k[1].startswith("foxess_modbus_Legacy Name_")}
    assert legacy

    placeholders = await _remove(hass, SECOND_INVERTER_ID, remove_entities=False)
    assert placeholders["reattach_name"] == "Legacy Name"

    result = await _add_new_inverter(hass, ENTRY_ID, friendly_name=reenter_name)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    after = _entity_snapshot(hass, ENTRY_ID)
    new_id = _new_inverter_id(entry)
    assert entry.data[INVERTERS][new_id]["unique_id_prefix"] == reenter_name
    # Removal discarded the old inverter's options; re-adding doesn't bring them back
    assert new_id not in entry.options.get(INVERTERS, {})

    if reenter_name == "Legacy Name":
        # Same unique IDs: the very same registry entries and entity IDs are reused
        for key, (registry_id, entity_id, _) in legacy.items():
            assert after[key][:2] == (registry_id, entity_id)
        assert len(after) == len(before)
    else:
        # Different unique IDs: the kept entities stay orphaned and new ones are created alongside
        for key, value in legacy.items():
            assert after[key] == value
        new_keys = set(after) - set(before)
        assert new_keys
        assert all(uid.startswith("foxess_modbus_Garage_") for _, uid in new_keys)

    await hass.config_entries.async_unload(ENTRY_ID)
    await hass.async_block_till_done()


@pytest.mark.usefixtures("fake_clients", "autodetect")
async def test_customisations_survive_adding_and_removing_the_other_inverter(hass: HomeAssistant) -> None:
    entry = _make_entry()
    await _setup(hass, entry)
    pro = _entity_snapshot(hass, ENTRY_ID)
    (sensor_a, sensor_b) = sorted(k for k in pro if k[0] == "sensor")[:2]

    # Customise while unloaded, as a user might have done long ago (disabling a loaded entity schedules a reload)
    assert await hass.config_entries.async_unload(ENTRY_ID)
    await hass.async_block_till_done()
    entity_registry = er.async_get(hass)
    device_registry = dr.async_get(hass)
    area = ar.async_get(hass).async_create("Plant room")
    renamed = entity_registry.async_update_entity(
        pro[sensor_a][1], new_entity_id="sensor.my_renamed_pro_sensor", name="My renamed sensor"
    )
    disabled = entity_registry.async_update_entity(pro[sensor_b][1], disabled_by=er.RegistryEntryDisabler.USER)
    (pro_device,) = dr.async_entries_for_config_entry(device_registry, ENTRY_ID)
    device_registry.async_update_device(pro_device.id, name_by_user="Main inverter", area_id=area.id)
    assert await hass.config_entries.async_setup(ENTRY_ID)
    await hass.async_block_till_done()

    def assert_customisations_intact() -> None:
        e_a = entity_registry.async_get(renamed.entity_id)
        assert e_a is not None
        assert (e_a.id, e_a.unique_id, e_a.name) == (renamed.id, renamed.unique_id, "My renamed sensor")
        e_b = entity_registry.async_get(disabled.entity_id)
        assert e_b is not None
        assert (e_b.id, e_b.disabled_by) == (disabled.id, er.RegistryEntryDisabler.USER)
        device = device_registry.async_get(pro_device.id)
        assert device is not None
        assert (device.name_by_user, device.area_id) == ("Main inverter", area.id)

    assert_customisations_intact()
    result = await _add_new_inverter(hass, ENTRY_ID)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert_customisations_intact()

    await _remove(hass, _new_inverter_id(entry), remove_entities=True)
    assert_customisations_intact()
    assert entry.data[INVERTERS] == {EXISTING_INVERTER_ID: EXISTING_INVERTER}

    await hass.config_entries.async_unload(ENTRY_ID)
    await hass.async_block_till_done()


@pytest.mark.usefixtures("two_inverter_entry")
async def test_old_device_from_earlier_model_is_left_alone(hass: HomeAssistant) -> None:
    """A device left over from a different model (same friendly name) isn't matched, so it is never deleted"""
    device_registry = dr.async_get(hass)
    # The integration uses 4-part device identifiers (see ModbusEntityMixin.device_info); HA's types say 2-part
    old_identifier: Any = (DOMAIN, "H3-8.0-E", "AUX", NEW_FRIENDLY_NAME)
    old = device_registry.async_get_or_create(config_entry_id=ENTRY_ID, identifiers={old_identifier})
    await _remove(hass, SECOND_INVERTER_ID, remove_entities=True)
    assert device_registry.async_get(old.id) is not None


@pytest.mark.usefixtures("two_inverter_entry")
async def test_device_shared_with_another_integration_is_only_detached(hass: HomeAssistant) -> None:
    if hasattr(dr.DeviceEntry, "config_entry_id"):
        pytest.skip("Since HA 2026.9 a device belongs to exactly one config entry, so it can't be shared")
    device_registry = dr.async_get(hass)
    entity_registry = er.async_get(hass)
    ten_identifier: Any = (DOMAIN, "H3-10.0-E", "AUX", NEW_FRIENDLY_NAME)  # 4-part, see above
    (ten_device,) = [
        d for d in dr.async_entries_for_config_entry(device_registry, ENTRY_ID) if ten_identifier in d.identifiers
    ]
    other = MockConfigEntry(domain="other_integration", entry_id="other_entry")
    other.add_to_hass(hass)
    device_registry.async_get_or_create(
        config_entry_id=other.entry_id, identifiers={("other_integration", "abc")}, connections=set()
    )
    device_registry.async_update_device(ten_device.id, add_config_entry_id=other.entry_id)
    other_entity = entity_registry.async_get_or_create(
        "sensor", "other_integration", "xyz", config_entry=other, device_id=ten_device.id
    )

    await _remove(hass, SECOND_INVERTER_ID, remove_entities=True)

    device = device_registry.async_get(ten_device.id)
    assert device is not None
    assert device.config_entries == {other.entry_id}
    assert entity_registry.async_get(other_entity.entity_id) is not None
    assert not [e for e in er.async_entries_for_config_entry(entity_registry, ENTRY_ID) if e.device_id == ten_device.id]


async def test_left_over_options_are_not_offered_for_removal(hass: HomeAssistant) -> None:
    entry = _two_inverter_entry()
    options = copy.deepcopy(dict(entry.options))
    options[INVERTERS]["99999999-0000-4000-8000-000000000000"] = {"poll_rate": 5}
    entry = MockConfigEntry(
        domain=DOMAIN, entry_id=ENTRY_ID, unique_id=DOMAIN, version=7, data=dict(entry.data), options=options
    )
    entry.add_to_hass(hass)

    result = await hass.config_entries.options.async_init(ENTRY_ID)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "remove_inverter"})
    assert sorted(_inverter_select_values(result)) == sorted([EXISTING_INVERTER_ID, SECOND_INVERTER_ID])
    hass.config_entries.options.async_abort(result["flow_id"])
