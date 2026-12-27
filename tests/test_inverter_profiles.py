import re

import pytest

from custom_components.foxess_modbus.common.types import ConnectionType
from custom_components.foxess_modbus.common.types import Inv
from custom_components.foxess_modbus.common.types import InverterModel
from custom_components.foxess_modbus.inverter_profiles import INVERTER_PROFILES


def _detect(model: str) -> InverterModel:
    """Mirror the autodetect logic in modbus_controller (first matching profile wins)."""
    for profile in INVERTER_PROFILES.values():
        if re.match(profile.model_pattern, model):
            # The controller also requires the capacity to be parseable
            profile.inverter_capacity(model)
            return profile.model
    raise AssertionError(f"no profile matched '{model}'")


@pytest.mark.parametrize(
    ("model", "expected"),
    [
        # H3-Smart, as reported by most firmwares
        ("H3-12.0-Smart", InverterModel.H3_SMART),
        ("H3-15.0-Smart", InverterModel.H3_SMART),
        # Uppercase variant, seen with Manager 1.28+ (issues #1201, #1225)
        ("H3-12.0-SMART", InverterModel.H3_SMART),
        ("H3-15.0-SMART", InverterModel.H3_SMART),
        # OEM/installer variant of the H3-Smart (issue #1023)
        ("H3-10.0-M", InverterModel.H3_SMART),
        ("H3-12.0-M", InverterModel.H3_SMART),
        # Plain H3 must still fall through to the legacy profile
        ("H3-12.0", InverterModel.H3),
        ("H3-5.0-E", InverterModel.H3),
    ],
)
def test_h3_model_detection(model: str, expected: InverterModel) -> None:
    assert _detect(model) == expected


@pytest.mark.parametrize(
    ("model", "expected", "expected_inv"),
    [
        # The 15kW model is a rebadged H3-Pro (issue #1298)
        ("SK-HWR-15.0", InverterModel.SK_HWR_PRO, Inv.H3_PRO_122),
        ("SK-HWR-15", InverterModel.SK_HWR_PRO, Inv.H3_PRO_122),
        # The smaller models are rebadged H3s
        ("SK-HWR-6", InverterModel.SK_HWR, Inv.H3_PRE180),
        ("SK-HWR-8", InverterModel.SK_HWR, Inv.H3_PRE180),
        ("SK-HWR-12.0", InverterModel.SK_HWR, Inv.H3_PRE180),
        # The Smart models must not be affected by their size
        ("SK-HWR-8.0 SMART", InverterModel.SK_HWR_SMART, Inv.H3_SMART),
        ("SK-HWR-15.0 SMART", InverterModel.SK_HWR_SMART, Inv.H3_SMART),
    ],
)
def test_sk_hwr_model_detection(model: str, expected: InverterModel, expected_inv: Inv) -> None:
    detected = _detect(model)
    assert detected == expected
    profile = INVERTER_PROFILES[detected].connection_types[ConnectionType.AUX]
    assert profile.get_inv_for_version(None) == expected_inv
