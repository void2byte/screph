"""Regression for the selected FakerInput backend's passive readiness gate."""

from types import SimpleNamespace

import pytest

from screph_input import preflight
from screph_input.input_devices.faker_input import (
    FakerInputInputEmulator,
)
from screph_input.windows_native.faker_input_transport import (
    FakerInputProbe,
    FakerInputTransport,
)


@pytest.mark.parametrize("device_ready", [True, False])
def test_faker_input_preflight_uses_instance_probe_without_actuation(monkeypatch, device_ready):
    probes = []

    def probe(transport):
        probes.append(transport)
        return FakerInputProbe(device_ready, "fixture readiness", "fixture-device")

    def forbidden(*_args, **_kwargs):
        raise AssertionError("passive preflight must not initialize input or install a driver")

    monkeypatch.setattr(FakerInputTransport, "probe", probe)
    monkeypatch.setattr(FakerInputInputEmulator, "initialize", forbidden)
    monkeypatch.setattr(FakerInputInputEmulator, "prepare", forbidden)
    monkeypatch.setattr(preflight, "qualify_gui_input_backend", lambda *_a: SimpleNamespace(ready=True))

    result = preflight.preflight_gui_actuation(
        {"actuation_mode": "live"},
        require_live_approval=False,
        _settings={"connection_mode": "faker_input"},
    )

    assert len(probes) == 1
    assert result.backend == "faker_input"
    assert result.ready is device_ready
    assert "missing 1 required positional argument" not in result.detail
    if not device_ready:
        assert result.detail == "FakerInput virtual HID device is not ready"
