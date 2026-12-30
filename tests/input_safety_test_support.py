"""No native observer, UI or hardware in deterministic input unit tests."""
import pytest
from screph_input.input_devices import emergency
from screph_input.input_devices.protocol import FLAG_MOVE


def assert_move_dispatch(safety, device, write_count):
    """One native check per MOVE, including the one refused before the write."""
    probes = []

    def probe():
        probes.append(write_count())
        if write_count() == 2:
            raise RuntimeError("synthetic loss of native ownership")

    safety._platform.assert_dispatch_ready = probe
    device._send_command(FLAG_MOVE, x=2, y=-1)
    device._send_command(FLAG_MOVE, x=1)
    with pytest.raises(emergency.InputEmergencyStopped):
        device._send_command(FLAG_MOVE, y=3)
    assert probes == [0, 1, 2]
    assert write_count() == 2


class SafetyClock:
    def __init__(self):
        self.value = 100.0
    def __call__(self):
        return self.value
    def advance(self, seconds):
        self.value += seconds


class ReadySafetyHost:
    def __init__(self, owner):
        self.owner = owner
    def start(self):
        self.request_warning(self.owner.status().generation)
    def request_warning(self, generation):
        self.owner.publish_warning_visible(generation)
        self.owner._clock.advance(self.owner.status().remaining_ms / 1000)
    def assert_dispatch_ready(self):
        pass


@pytest.fixture(autouse=True)
def isolated_input_safety(monkeypatch):
    owner = emergency.InputSafetyCoordinator(platform_factory=ReadySafetyHost, _clock=SafetyClock())
    from screph_input.input_devices import desktop
    monkeypatch.setattr(desktop, "foreground_identity", lambda: (101, 202, 303))
    monkeypatch.setattr(emergency, "_GLOBAL", owner)
    yield owner
    if owner._worker is not None:
        owner._worker.join(3)


@pytest.fixture(autouse=True)
def input_dispatch_ticket(isolated_input_safety):
    """Explicit synthetic execution lane for low-level transport unit checks."""
    owner = isolated_input_safety
    with owner.command_scope(owner.capture_ticket()):
        yield
