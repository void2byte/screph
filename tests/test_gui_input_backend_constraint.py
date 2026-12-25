from tests.input_safety_test_support import isolated_input_safety
"""Program transport restrictions never send real input or change settings."""
import pytest

from automation_runtime import create_gui_actuator, preflight_gui_actuation
from screph_input.actuation import GuiActuationError
from tests.test_automation_input_actions import input_owner


@pytest.mark.parametrize("allowed", [[], "hid", [True], ["unknown"], ["HID"], [" hid "]])
def test_invalid_constraint_fails_before_backend_probe(allowed):
    result = preflight_gui_actuation(
        {"actuation_mode": "live", "allow_live_actuation": True,
         "allowed_input_backends": allowed}, _settings={"connection_mode": "hid"})
    assert not result.ready
    assert "allowed_input_backends" in result.detail


def test_public_actuator_uses_frozen_operation_settings_and_captured_constraint(input_owner):
    owner, device, settings = input_owner
    allowed = ["serial"]
    actuator = create_gui_actuator({"actuation_mode": "live", "allow_live_actuation": True,
                                   "allowed_input_backends": allowed})
    # Inject an existing fake transport, retaining the actual preflight callback.
    owner._preflight = actuator._preflight
    actuator._api = owner
    settings["connection_mode"] = "hid"
    allowed.append("hid")
    with pytest.raises(GuiActuationError, match="not authorized"):
        actuator.press_key("f1", 1)
    assert not device.events
    assert settings["connection_mode"] == "hid"
    actuator.close()


@pytest.mark.parametrize("backend", ["hid", "serial"])
def test_arduino_constraint_allows_selected_transport_to_reach_readiness(monkeypatch, backend):
    from types import SimpleNamespace
    from screph_input import preflight
    probes = []
    monkeypatch.setattr(preflight, "qualify_gui_input_backend",
                        lambda profile: probes.append(profile.backend_id) or SimpleNamespace(
                            ready=False, issues=[SimpleNamespace(detail="fixture unavailable", repair_hint="fixture")]))
    result = preflight_gui_actuation(
        {"actuation_mode": "live", "allow_live_actuation": True,
         "allowed_input_backends": ["hid", "serial"]}, _settings={"connection_mode": backend})
    assert probes == [backend]
    assert not result.ready and "fixture unavailable" in result.detail
