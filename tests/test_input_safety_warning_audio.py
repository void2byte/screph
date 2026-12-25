"""Admission audio is always fake here: no windows, hardware or playback."""
import threading
import sys
from types import SimpleNamespace

import pytest

from screph_input import safety_ui as ui
from screph_input.input_devices import emergency
from tests.input_safety_test_support import SafetyClock
from tests.test_input_safety_admission import ManualPresentation


@pytest.mark.parametrize("phase, ending", [
    ("operator_active", "управление у пользователя"),
    ("waiting_control", "ожидание управления"),
    ("control_unavailable", "восстановление связи"),
])
def test_runtime_control_state_is_visible_without_starting_input(phase, ending):
    owner = emergency.InputSafetyCoordinator(platform_factory=ManualPresentation)
    owner.set_control_presentation(lambda: phase)
    status = owner.status()
    assert not status.armed and ui.indicator_label(status, None).endswith(ending)
    owner.pause.toggle_manual()
    assert owner.status().phase == "manual_pause"
    owner.pause.toggle_manual()
    owner.set_control_presentation(None)
    assert owner.status().phase != phase


def on_native_lane(host, callback):
    errors = []
    def run():
        try:
            callback()
        except BaseException as exc:
            errors.append(exc)
    host._thread = threading.Thread(target=run, name="fake-native-warning-lane")
    host._thread.start()
    host._thread.join(1)
    assert not host._thread.is_alive()
    return errors


@pytest.fixture
def warning(monkeypatch):
    from screph_input import input_warning
    monkeypatch.setattr(input_warning, "_virtual_desktop", lambda: False)
    clock = SafetyClock()
    owner = emergency.InputSafetyCoordinator(platform_factory=ManualPresentation, _clock=clock)
    class Receiver: pass
    receiver = Receiver()
    ticket = owner.reserve_ticket(receiver=receiver)
    owner.ensure_ready()
    host = ui.WindowsInputSafetyHost(owner)
    tones = []
    monkeypatch.setattr(ui, "_play_admission_tone", lambda: tones.append((threading.current_thread(), clock.value)))
    return SimpleNamespace(**locals())


def test_guest_without_countdown_shows_active_label_and_waits_for_composition(warning, monkeypatch):
    from screph_input import input_warning
    s = warning
    s.owner.stop_receiving(s.receiver)
    monkeypatch.setattr(input_warning, "_virtual_desktop", lambda: True)
    ticket = s.owner.reserve_ticket(receiver=s.receiver)
    before = s.owner.status()
    assert before.phase == "preparing" and before.remaining_ms == 0 and not before.armed
    with pytest.raises(emergency.InputEmergencyStopped, match="visibility"):
        s.owner.check_dispatch(ticket)
    assert not on_native_lane(s.host, lambda: s.host._announce_warning(s.ticket.generation))
    assert not s.owner.status().armed
    assert not on_native_lane(s.host, lambda: s.host._announce_warning(ticket.generation))
    after = s.owner.status()
    assert after.armed and not s.tones and ui.indicator_label(before, None) == ui.indicator_label(after, None)
    s.owner.check_dispatch(ticket)
    s.owner.latch("test stop")
    with pytest.raises(emergency.InputEmergencyStopped):
        s.owner.check_dispatch(ticket)


def test_delayed_show_tone_once_before_full_four_second_admission(warning):
    s = warning
    s.clock.advance(30)  # Native presentation can arrive late; this is not warning time.
    assert not s.owner.status().armed
    assert not on_native_lane(s.host, lambda: s.host._announce_warning(s.ticket.generation))
    assert len(s.tones) == 1 and s.tones[0][0] is s.host._thread
    assert s.owner.status().remaining_ms == 4000
    s.clock.advance(3.999)
    with pytest.raises(emergency.InputEmergencyStopped, match="visibility"):
        s.owner.check_dispatch(s.ticket)
    assert not on_native_lane(s.host, lambda: s.host._announce_warning(s.ticket.generation))
    assert len(s.tones) == 1
    s.clock.advance(.001)
    s.owner.check_dispatch(s.ticket)
    assert s.owner.status().armed
    assert not on_native_lane(s.host, lambda: s.host._announce_warning(s.ticket.generation))
    assert len(s.tones) == 1


def test_tone_duration_not_deducted_from_countdown(warning, monkeypatch):
    s = warning
    def tone():
        assert s.owner.status().phase == "preparing"
        s.clock.advance(.120)
    monkeypatch.setattr(ui, "_play_admission_tone", tone)
    assert not on_native_lane(s.host, lambda: s.host._announce_warning(s.ticket.generation))
    assert s.owner.status().remaining_ms == 4000
    s.clock.advance(3.999)
    with pytest.raises(emergency.InputEmergencyStopped, match="visibility"):
        s.owner.check_dispatch(s.ticket)
    s.clock.advance(.001)
    s.owner.check_dispatch(s.ticket)


@pytest.mark.parametrize("pause_at", ["before_show", "during_tone"])
def test_pause_cannot_hide_warning_receipt_or_shorten_countdown(warning, monkeypatch, pause_at):
    s = warning
    if pause_at == "before_show":
        s.owner.toggle_pause()
    def tone():
        s.tones.append("played")
        if pause_at == "during_tone":
            s.owner.toggle_pause()
        s.clock.advance(.120)
    monkeypatch.setattr(ui, "_play_admission_tone", tone)
    # The native refresh only announces a visible preparing surface.
    assert s.owner.status().phase == "preparing"
    assert not on_native_lane(s.host, lambda: s.host._announce_warning(s.ticket.generation))
    assert s.tones == ["played"]
    assert s.owner.status().phase == "warning" and s.owner.status().remaining_ms == 4000
    assert s.owner.pause.requested.is_set() and not s.owner.status().armed
    s.clock.advance(3.999)
    with pytest.raises(emergency.InputEmergencyStopped, match="visibility"):
        s.owner.check_dispatch(s.ticket)
    s.clock.advance(.001)
    assert s.owner.status().phase == "manual_pause" and not s.owner.status().armed
    assert s.owner.pause.requested.is_set()
    assert not on_native_lane(s.host, lambda: s.host._announce_warning(s.ticket.generation))
    assert s.tones == ["played"]


@pytest.mark.parametrize("revoke", ["panic", "stop_host", "last_receiver", "new_admission"])
def test_revocation_during_tone_does_not_publish_old_admission(warning, monkeypatch, revoke):
    s = warning
    published = []
    original_publish = s.owner.publish_warning_visible
    monkeypatch.setattr(s.owner, "publish_warning_visible", lambda generation: (published.append(generation), original_publish(generation)))
    def tone():
        if revoke == "panic": s.owner.latch("during tone")
        elif revoke == "stop_host": s.host._stop.set()
        else:
            s.owner.stop_receiving(s.receiver)
            if revoke == "new_admission": s.owner.reserve_ticket(receiver=s.receiver)
    monkeypatch.setattr(ui, "_play_admission_tone", tone)
    assert not on_native_lane(s.host, lambda: s.host._announce_warning(s.ticket.generation))
    assert not published and not s.owner.status().armed


def test_idle_then_new_session_has_new_generation_and_new_tone(warning):
    s = warning
    assert not on_native_lane(s.host, lambda: s.host._announce_warning(s.ticket.generation))
    s.owner.stop_receiving(s.receiver)
    assert s.owner.status().phase == "idle"
    next_ticket = s.owner.reserve_ticket(receiver=s.receiver)
    assert next_ticket.generation != s.ticket.generation
    assert not on_native_lane(s.host, lambda: s.host._announce_warning(next_ticket.generation))
    assert len(s.tones) == 2 and s.owner.status().remaining_ms == 4000


def test_stale_timer_and_wrong_lane_do_not_play(warning):
    s = warning
    assert not on_native_lane(s.host, lambda: s.host._announce_warning(s.ticket.generation + 1))
    assert not s.tones
    with pytest.raises(RuntimeError, match="native presentation thread"):
        s.host._announce_warning(s.ticket.generation)
    assert not s.tones and s.owner.status().phase == "preparing"


def test_audio_error_does_not_publish_or_retry_same_generation(warning, monkeypatch):
    s = warning
    def fail():
        s.tones.append("failed")
        raise RuntimeError("audio unavailable")
    monkeypatch.setattr(ui, "_play_admission_tone", fail)
    errors = on_native_lane(s.host, lambda: s.host._announce_warning(s.ticket.generation))
    assert len(errors) == 1 and str(errors[0]) == "audio unavailable"
    assert s.owner.status().phase == "preparing" and not s.owner.status().armed
    # The native refresh handler catches this error and fails the platform.
    s.owner.platform_failed(str(errors[0]))
    assert not on_native_lane(s.host, lambda: s.host._announce_warning(s.ticket.generation))
    assert len(s.tones) == 1 and not s.owner.status().ready


def test_fixed_bounded_native_tone_api_is_fake(monkeypatch):
    calls = []
    monkeypatch.setitem(sys.modules, "winsound", SimpleNamespace(Beep=lambda *args: calls.append(args)))
    ui._play_admission_tone()
    assert calls == [(880, 120)]
