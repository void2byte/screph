"""New ROI delegation hands frozen authority to the common chat, once."""
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QWidget, QComboBox

from screen_selector.cv.auto_tune.new_region_workflow import (
    NewRegionAutoTuneWorkflow, RepeatedMessage, ENABLED, ASK_PROMPT,
)
from tests.selector_voice_support import (
    add_voice_target, annotation_delivery, install_voice_project,
)


class Settings:
    def __init__(self):
        self.values = {ENABLED: True, ASK_PROMPT: True}

    def get_setting(self, key, default=None, **_kwargs):
        return self.values.get(key, default)

    def set_setting(self, key, value):
        self.values[key] = value


class Voice(QObject):
    annotation_updated = Signal(object)
    annotation_cancelled = Signal(object)
    editor_activity_changed = Signal(bool)

    def __init__(self):
        super().__init__()
        self.busy = False

    def has_active_session(self):
        return self.busy


class Target:
    def __init__(self, panel):
        self.identity = {"element_id": panel.selected}
        self.closed = False
        self.stale = False
        panel.targets.append(self)

    def validate(self):
        if self.stale or self.closed:
            raise ValueError("target stale")

    def close(self):
        self.closed = True


@pytest.fixture
def workflow(qtbot, monkeypatch):
    panel = QWidget()
    qtbot.addWidget(panel)
    panel.selected = "A"
    panel.targets = []
    errors = []
    panel.background_auto_tune = SimpleNamespace(
        report_admission_error=lambda element, error: errors.append((element, str(error))))
    panel.mw = SimpleNamespace(
        ui_manager=SimpleNamespace(voice_annotation_handler=Voice()),
        settings_manager=Settings(),
        voice_session_runtime=SimpleNamespace(service=SimpleNamespace(active_session_id=None)))
    install_voice_project(panel.mw)
    add_voice_target(panel.mw, "A")
    add_voice_target(panel.mw, "B")
    now = [0.0]
    calls = []
    def open_chat(panel, **kwargs):
        calls.append(kwargs)
        return object()
    flow = NewRegionAutoTuneWorkflow(panel, target_factory=Target,
                                     open_chat=open_chat, clock=lambda: now[0])
    monkeypatch.setattr(flow, "_voice_ready", lambda: False)
    flow.test_clock, flow.test_calls, flow.test_errors = now, calls, errors
    yield flow
    flow.close()


def test_primary_description_never_becomes_chat_message_and_target_stays_a(workflow):
    flow = workflow
    assert flow.capture("A", "plates", wait_primary=True)
    flow.pump()
    assert not flow.test_calls
    flow.panel.selected = "B"
    flow.voice_handler.annotation_updated.emit(annotation_delivery(flow.panel.mw, "A", "primary code annotation"))
    flow.pump()
    assert len(flow.test_calls) == 1
    call = flow.test_calls[0]
    assert call["roi_target"].identity["element_id"] == "A"
    assert call["initial_task"] == ""
    assert call["submit_initial_task"] is False
    flow.close()
    assert not call["roi_target"].closed  # Ownership transferred to chat.


@pytest.mark.parametrize("repeat,ask,text,expected,submit", [
    (False, True, "old one-shot", "", False),
    (False, False, "old one-shot", "", True),
    (True, True, "plate area", "plate area", True),
    (True, False, "plate area", "plate area", True),
    (True, True, "", "", True),
])
def test_explicit_automatic_policy_never_reuses_old_once_text(workflow, repeat, ask, text, expected, submit):
    flow = workflow
    flow.panel.new_region_message = RepeatedMessage(repeat, text if repeat else "old message")
    flow.panel._auto_tune_prompt_mode = "once"
    flow.panel._auto_tune_prompt_text = "old one-shot"
    flow.settings.set_setting(ASK_PROMPT, ask)
    assert flow.capture("A", "A", wait_primary=False)
    flow.pump()
    assert flow.test_calls[0]["initial_task"] == expected
    assert flow.test_calls[0]["submit_initial_task"] is submit
    flow.pump()
    assert len(flow.test_calls) == 1


@pytest.mark.parametrize("ask,shown,submit", [(True, "plate area", False), (False, "", True)])
def test_pinned_tuning_request_is_shown_and_never_sent_by_itself(workflow, ask, shown, submit):
    flow = workflow
    flow.panel._auto_tune_prompt_mode = "pinned"
    flow.panel._auto_tune_prompt_text = "plate area"
    flow.settings.set_setting(ASK_PROMPT, ask)
    assert flow.capture("A", "A", wait_primary=False)
    flow.pump()
    call = flow.test_calls[0]
    assert (call["initial_task"], call["submit_initial_task"]) == (shown, submit)


def test_physical_voice_lease_drains_before_chat_opens(workflow):
    flow = workflow
    flow.capture("A", "A", wait_primary=True)
    flow.voice_handler.busy = True
    flow.voice_handler.annotation_updated.emit(annotation_delivery(flow.panel.mw, "A", "text"))
    flow.pump()
    assert not flow.test_calls
    flow.voice_handler.busy = False
    flow.panel.mw.voice_session_runtime.service.active_session_id = "draining"
    flow.pump()
    assert not flow.test_calls
    flow.panel.mw.voice_session_runtime.service.active_session_id = None
    flow.pump()
    assert len(flow.test_calls) == 1


def test_available_voice_starts_in_common_composer_after_primary(workflow, monkeypatch):
    flow = workflow
    starts = []
    flow.open_chat = lambda *_args, **_kwargs: SimpleNamespace(start_roi_dictation=lambda: starts.append(True))
    monkeypatch.setattr(flow, "_voice_ready", lambda: True)
    flow.capture("A", "A", wait_primary=True)
    flow.pump()
    assert not starts
    flow.voice_handler.annotation_updated.emit(annotation_delivery(flow.panel.mw, "A", "primary"))
    flow.pump()
    assert starts == [True]


@pytest.mark.parametrize("reason", ["stale", "timeout", "disabled", "close"])
def test_pending_target_released_without_chat_or_model(workflow, reason):
    flow = workflow
    flow.capture("A", "A", wait_primary=True)
    target = flow.panel.targets[0]
    if reason == "stale":
        target.stale = True
    elif reason == "timeout":
        flow.test_clock[0] = 181
    elif reason == "disabled":
        flow.settings.set_setting(ENABLED, False)
    else:
        flow.close()
    flow.pump()
    assert target.closed
    assert not flow.pending and not flow.test_calls
    assert not flow.timer.isActive()


@pytest.mark.parametrize("failure", [None, ValueError("chat unavailable")])
def test_rejected_chat_admission_closes_target(workflow, failure):
    flow = workflow
    def reject(*args, **kwargs):
        if failure is not None:
            raise failure
        return None
    flow.open_chat = reject
    flow.capture("A", "A", wait_primary=False)
    flow.pump()
    assert flow.panel.targets[0].closed
    assert not flow.pending
    assert flow.test_errors


def test_no_configured_primary_start_cannot_strand_pending_chat(workflow):
    flow = workflow
    flow.capture("A", "A", wait_primary=True)
    flow.pump()
    assert not flow.test_calls
    flow.test_clock[0] = 1.1
    flow.pump()
    assert len(flow.test_calls) == 1


def test_invalid_repeat_text_releases_capture(workflow):
    flow = workflow
    flow.panel.new_region_message = RepeatedMessage(True, "x" * 4001)
    assert not flow.capture("A", "A", wait_primary=False)
    assert flow.panel.targets[0].closed
    assert flow.test_errors and not flow.pending


def test_opt_in_defaults_and_eligibility(workflow):
    from screen_selector.cv.settings_schema import CV_USER_DEFAULTS
    from screen_selector.cv.panel.constants import MODE_KEY_ROLE
    from screen_selector.cv.auto_tune.new_region_prompt import create_new_region_control
    assert CV_USER_DEFAULTS["cv"]["autotune"]["new_regions"] == {"enabled": False, "ask_prompt": True}
    flow = workflow
    flow.settings.set_setting(ENABLED, False)
    assert not flow.capture("A", "A", wait_primary=False)
    assert not flow.panel.targets
    panel = flow.panel
    panel.mode_box = QComboBox(panel)
    for index, key in enumerate(("no_processing", "pipeline_linear", "single_method")):
        panel.mode_box.addItem(key)
        panel.mode_box.setItemData(index, key, MODE_KEY_ROLE)
    checkbox = create_new_region_control(panel)
    assert checkbox.isEnabled()
    checkbox.setChecked(True)
    assert flow.settings.get_setting(ENABLED) is True
    panel.mode_box.setCurrentIndex(1)
    assert not checkbox.isEnabled()
    assert "Цепочка и граф" in checkbox.toolTip()
    panel.mode_box.setCurrentIndex(2)
    assert checkbox.isEnabled()
