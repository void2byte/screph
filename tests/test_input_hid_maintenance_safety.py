"""Explicit maintenance owner fixtures; no device open, flash or native input."""
from types import SimpleNamespace
from contextlib import contextmanager
import pytest
from tests.input_safety_test_support import isolated_input_safety
from automation_runtime.manager_gui.gui_automation.InputEmulationLibrary.gui import input_emulation_tab as ui
from screph_input.input_devices import emergency


class QueuedThread:
    queued = []
    def __init__(self, *, target, **_kwargs):
        self.target, self.alive = target, False
    def start(self):
        self.alive = True
        self.queued.append(self)
    def is_alive(self):
        return self.alive
    def run(self):
        try:
            self.target()
        finally:
            self.alive = False


class Wrapper:
    def __init__(self):
        self.effects, self.releases = 0, 0
        self.settings = {"connection_mode": "hid"}
    def current_connection_mode(self):
        return "hid"
    @contextmanager
    def action(self, _cancel):
        yield self, dict(self.settings)
    def enter_bootloader(self):
        emergency.check_input_dispatch()
        self.effects += 1
    def release_for_emergency(self):
        self.releases += 1
        return {"status": "confirmed", "backend": "hid"}


def fixture_tab(monkeypatch):
    QueuedThread.queued = []
    wrapper, logs, errors, scans = Wrapper(), [], [], []
    monkeypatch.setattr(ui, "input_emulator", wrapper)
    monkeypatch.setattr(ui, "load_input_emulation_settings", lambda **_kwargs: dict(wrapper.settings))
    monkeypatch.setattr(ui.threading, "Thread", QueuedThread)
    def abort(diagnostic, message=None):
        logs.append(diagnostic)
        errors.append(message if message is not None else diagnostic)

    tab = SimpleNamespace(_hid_bootloader_thread=None, _flash_request=None,
        tr=lambda text: text, _append_log=logs.append, _abort_flash_preflight=abort,
        _port_snapshot=lambda: {}, _bootloader_wait_timer=SimpleNamespace(start=lambda: None, stop=lambda: None),
        _find_bootloader_port=lambda: scans.append("scan") or "")
    return tab, wrapper, logs, errors, scans


def test_hid_maintenance_scoped_worker_then_owner_poll(monkeypatch, isolated_input_safety):
    tab, wrapper, logs, errors, scans = fixture_tab(monkeypatch)
    ui.InputEmulationSettingsTab._begin_hid_bootloader_flash(tab, "avrdude", "firmware")
    assert wrapper.effects == 0 and len(QueuedThread.queued) == 1
    QueuedThread.queued[0].run()
    assert wrapper.effects == 1
    ui.InputEmulationSettingsTab._on_bootloader_wait_timeout(tab)
    assert scans == ["scan"] and not errors
    assert "hid_result" not in tab._flash_request
    assert tab._flash_request["safety_ticket"].generation == 0
    assert wrapper in isolated_input_safety._participants


def test_hid_maintenance_queued_before_panic_never_replays_after_continue(monkeypatch, isolated_input_safety):
    tab, wrapper, logs, errors, scans = fixture_tab(monkeypatch)
    owner = isolated_input_safety
    owner.capture_ticket()
    ui.InputEmulationSettingsTab._begin_hid_bootloader_flash(tab, "avrdude", "firmware")
    # Complete the owner release without starting the fake queued worker.
    owner.latch("panic before maintenance scheduling dispatch")
    owner._release((wrapper,))
    dialog = owner.describe_dialog()
    owner.resolve_dialog(dialog_id=dialog["dialog_id"], generation=dialog["generation"], button="continue")
    QueuedThread.queued[0].run()
    ui.InputEmulationSettingsTab._on_bootloader_wait_timeout(tab)
    assert wrapper.effects == 0 and wrapper.releases == 1
    assert len(errors) == 1 and scans == []


def test_hid_maintenance_pending_is_observable_without_duplicate_or_port_scan(monkeypatch, isolated_input_safety):
    tab, wrapper, logs, errors, scans = fixture_tab(monkeypatch)
    ui.InputEmulationSettingsTab._begin_hid_bootloader_flash(tab, "avrdude", "firmware")
    tab._flash_request["started_at"] -= 20
    ui.InputEmulationSettingsTab._on_bootloader_wait_timeout(tab)
    ui.InputEmulationSettingsTab._begin_hid_bootloader_flash(tab, "avrdude", "firmware")
    assert len(QueuedThread.queued) == 1 and wrapper.effects == 0
    assert tab._flash_request["pending_reported"] and scans == [] and not errors


def test_hid_maintenance_completed_before_panic_cannot_start_flash_after_resume(monkeypatch, isolated_input_safety):
    tab, wrapper, logs, errors, scans = fixture_tab(monkeypatch)
    owner = isolated_input_safety
    ui.InputEmulationSettingsTab._begin_hid_bootloader_flash(tab, "avrdude", "firmware")
    QueuedThread.queued[0].run()
    owner.latch("panic before Qt completion")
    owner._release((wrapper,))
    dialog = owner.describe_dialog()
    owner.resolve_dialog(dialog_id=dialog["dialog_id"], generation=dialog["generation"], button="continue")
    ui.InputEmulationSettingsTab._on_bootloader_wait_timeout(tab)
    assert wrapper.effects == 1 and scans == [] and len(errors) == 1


def test_hid_maintenance_rejects_settings_changed_while_queued(monkeypatch, isolated_input_safety):
    tab, wrapper, logs, errors, scans = fixture_tab(monkeypatch)
    ui.InputEmulationSettingsTab._begin_hid_bootloader_flash(tab, "avrdude", "firmware")
    wrapper.settings["hid_serial_number"] = "different-device"
    QueuedThread.queued[0].run()
    ui.InputEmulationSettingsTab._on_bootloader_wait_timeout(tab)
    assert wrapper.effects == 0 and scans == []
    assert len(errors) == 1 and "Настройки ввода изменились" in errors[0]
    assert "Input settings changed" in logs[-1]
    assert all(line.isascii() for line in logs)
