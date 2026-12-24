from typing import Any
from typing import Iterable
from typing import cast
from unittest.mock import MagicMock
from unittest.mock import patch

import pytest
from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.components.number import NumberEntity
from homeassistant.components.select import SelectEntity
from homeassistant.components.sensor import SensorEntity
from homeassistant.core import HomeAssistant
from syrupy.assertion import SnapshotAssertion
from syrupy.extensions.json import JSONSnapshotExtension

from custom_components.foxess_modbus.common.entity_controller import ModbusControllerEntity
from custom_components.foxess_modbus.common.types import ConnectionType
from custom_components.foxess_modbus.common.types import Inv
from custom_components.foxess_modbus.common.types import InverterModel
from custom_components.foxess_modbus.common.types import RegisterPollType
from custom_components.foxess_modbus.common.types import RegisterType
from custom_components.foxess_modbus.const import ENTITY_ID_PREFIX
from custom_components.foxess_modbus.const import INVERTER_BASE
from custom_components.foxess_modbus.const import INVERTER_CONN
from custom_components.foxess_modbus.const import UNIQUE_ID_PREFIX
from custom_components.foxess_modbus.entities.entity_descriptions import ENTITIES
from custom_components.foxess_modbus.entities.modbus_sensor import ModbusSensor
from custom_components.foxess_modbus.inverter_profiles import INVERTER_PROFILES
from custom_components.foxess_modbus.inverter_profiles import Version
from custom_components.foxess_modbus.inverter_profiles import create_entities
from custom_components.foxess_modbus.modbus_controller import ModbusController
from custom_components.foxess_modbus.modbus_controller import RegisterValue


@pytest.fixture
def snapshot_json(snapshot: SnapshotAssertion) -> SnapshotAssertion:
    return snapshot.use_extension(extension_class=JSONSnapshotExtension)


async def test_creates_all_entities(hass: HomeAssistant) -> None:
    controller = MagicMock()
    controller.hass = hass

    for profile in INVERTER_PROFILES.values():
        for connection_type, connection_type_profile in profile.connection_types.items():
            for entity_type in [SensorEntity, BinarySensorEntity, SelectEntity, NumberEntity]:
                controller.inverter_details = {
                    INVERTER_BASE: profile.model,
                    INVERTER_CONN: connection_type,
                    ENTITY_ID_PREFIX: "",
                    UNIQUE_ID_PREFIX: "",
                }

                # Asserts if e.g. the ModbusAddressSpecs match
                # We can't test IntegrationSensors (which have depends_on_other_entities=True), as HA throws up saying
                # that the entity it depends on doesn't exist (as we're not actually creating entities).
                entities = create_entities(entity_type, controller, filter_depends_on_other_entites=False)

                for entity in entities:
                    for address in cast(ModbusControllerEntity, entity).addresses:
                        for start, end in connection_type_profile.special_registers.invalid_register_ranges:
                            if start <= address <= end:
                                raise AssertionError(
                                    f"Profile {profile.model} Entity {entity.unique_id} address {address} lies in "
                                    f"range ({start}, {end})"
                                )


def pytest_generate_tests(metafunc: pytest.Metafunc) -> None:
    if "model" in metafunc.fixturenames:
        inputs = []
        for model, profile in INVERTER_PROFILES.items():
            for connection_type, connection_type_profile in profile.connection_types.items():
                for version in connection_type_profile.versions:
                    v = "latest" if version is None else f"v{version}"
                    inputs.append((model, connection_type, v))

        metafunc.parametrize(("model", "connection_type", "version"), inputs)


def test_entities(
    model: InverterModel, connection_type: ConnectionType, version: str, snapshot_json: SnapshotAssertion
) -> None:
    # syrupy doesn't like keys which aren't strings
    def _process(d: Any) -> None:
        if isinstance(d, dict):
            for k, v in d.copy().items():
                if not isinstance(k, str):
                    del d[k]
                    d[str(k)] = v
                _process(v)
        elif isinstance(d, str):
            pass
        elif isinstance(d, Iterable):
            for v in d:
                _process(v)

    connection_type_profile = INVERTER_PROFILES[model].connection_types[connection_type]
    v = None if version == "latest" else Version.parse(version.lstrip("v"))
    inv = connection_type_profile.get_inv_for_version(v)

    entities = []
    for entity_factory in ENTITIES:
        serialized = entity_factory.serialize(inv, connection_type_profile.register_type)
        if serialized is not None:
            _process(serialized)
            entities.append(serialized)

    entities.sort(key=lambda x: x.get("key", ""))

    assert entities == snapshot_json


@pytest.mark.parametrize(
    ("state", "high", "low", "status", "power"),
    [
        (0, 0, 0, "Idle", 0.0),
        (1, 65535, 64042, "Charging", -1.494),
        (2, 0, 213, "Discharging", 0.213),
        (3, 0, 0, None, 0.0),  # Unknown state
    ],
)
def test_p100_readings(state: int, high: int, low: int, status: str | None, power: float) -> None:
    """Decode captured P100 register values, including signed high-word-first power."""
    registers = {
        37621: state,
        39237: high,
        39238: low,
        39136: 65535,
        39137: 65449,
        39138: 64536,
        39605: 0,
        39606: 6130,
    }
    data = {address: RegisterValue(RegisterPollType.PERIODICALLY, value) for address, value in registers.items()}
    controller = MagicMock(_data=data, inverter_details={ENTITY_ID_PREFIX: ""})
    controller.read = ModbusController.read.__get__(controller)
    expected = {
        "invbatpower": power,
        "battery_charge": max(-power, 0),
        "battery_discharge": max(power, 0),
        "inv_power_Q": -0.087,
        "inv_power_factor": -1.0,
        "battery_charge_total": 61.3,
    }
    seen = set()
    for factory in ENTITIES:
        description = factory.serialize(Inv.P100, RegisterType.HOLDING)
        if description is None:
            continue
        key = description["key"]
        if key in expected or key == "battery_status":
            entity = factory.create_entity_if_supported(controller, Inv.P100, RegisterType.HOLDING)
            if key == "battery_status":
                assert isinstance(entity, SensorEntity)
                assert entity.native_value == status
            else:
                assert isinstance(entity, ModbusSensor)
                with patch.object(entity, "schedule_update_ha_state"):
                    entity.update_callback(set(registers))
                assert entity.native_value == pytest.approx(expected[key])
            seen.add(key)
    assert seen == set(expected) | {"battery_status"}


def test_p100_soc_limits_are_read_only() -> None:
    limits = {"min_soc": 46609, "max_soc": 46610, "min_soc_on_grid": 46611}
    seen = set()
    for factory in ENTITIES:
        description = factory.serialize(Inv.P100, RegisterType.HOLDING)
        if description is None:
            continue
        assert factory.entity_type is SensorEntity
        key = description["key"]
        if key in limits:
            assert description["addresses"] == [limits[key]]
            seen.add(key)
    assert seen == set(limits)
