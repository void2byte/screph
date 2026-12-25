from types import SimpleNamespace

from PySide6.QtWidgets import QCheckBox
import pytest

from application_test_lab.ros_film.automatic_region_scope import AutomaticRegionScope, ENABLED


class Settings:
    def __init__(self, enabled):
        self.values = {ENABLED: enabled, "cv.autotune.new_regions.ask_prompt": False,
                       "cv.autotune.prompt_text": "Keep the existing task"}
        self.writes = []

    def get_setting(self, key, default=None):
        return self.values.get(key, default)

    def set_setting(self, key, value):
        self.writes.append((key, value))
        self.values[key] = value


@pytest.fixture
def owner(qtbot):
    checkbox = QCheckBox()
    qtbot.addWidget(checkbox)
    checkbox.setChecked(True)
    settings = Settings(True)
    checkbox.toggled.connect(lambda checked: settings.set_setting(ENABLED, checked))
    panel = SimpleNamespace(
        mw=SimpleNamespace(settings_manager=settings),
        context_ports=SimpleNamespace(jobs=SimpleNamespace(is_running=False)),
        background_auto_tune=SimpleNamespace(busy=False, is_running=False),
        new_region_auto_tune=SimpleNamespace(pending={}),
        auto_tune_new_regions_chk=checkbox, findChildren=lambda kind: [],
    )
    deferred = []
    return SimpleNamespace(panel=panel, defer=deferred.append, deferred=deferred)


@pytest.mark.parametrize("enabled", [True, False])
def test_new_roi_cannot_delegate_until_scope_restores_original_setting(owner, enabled):
    from screen_selector.cv.auto_tune.new_region_workflow import capture_new_region

    settings = owner.panel.mw.settings_manager
    settings.values[ENABLED] = enabled
    owner.panel.auto_tune_new_regions_chk.setChecked(enabled)
    settings.writes.clear()
    before = dict(settings.values)
    signals = []
    owner.panel.auto_tune_new_regions_chk.toggled.connect(signals.append)
    scope = AutomaticRegionScope(owner).install()
    assert not settings.get_setting(ENABLED)
    assert not owner.panel.auto_tune_new_regions_chk.isChecked()
    assert capture_new_region(owner.panel, "fresh-ROI", "Fresh ROI") is False
    assert owner.deferred == [scope.close]
    scope.close()
    scope.close()
    assert settings.values == before
    assert owner.panel.auto_tune_new_regions_chk.isChecked() is enabled
    assert signals == []
    assert settings.writes == ([(ENABLED, False), (ENABLED, True)] if enabled else [])


def make_busy(panel, kind):
    if kind == "cv":
        panel.context_ports.jobs.is_running = True
    elif kind == "provider":
        panel._auto_tuner = SimpleNamespace(_bound_provider=SimpleNamespace(busy=True))
    elif kind == "transport":
        panel._auto_tuner = SimpleNamespace(_bound_provider=SimpleNamespace(runtime=SimpleNamespace(in_flight=True)))
    elif kind == "awaiting_description":
        panel.background_auto_tune.busy = True
    elif kind == "background_draining":
        panel.background_auto_tune.is_running = True
    elif kind == "pending_description":
        panel.new_region_auto_tune.pending["request-A"] = object()
    elif kind in {"chat_provider", "chat_waiter", "chat_cv"}:
        panel.mw.ai_agent_roi_workspaces = {"roi-A": SimpleNamespace(
            is_chat_busy=lambda: kind == "chat_provider",
            _delegated_execution=SimpleNamespace(waiter=SimpleNamespace(active=kind == "chat_waiter")),
            runtime=SimpleNamespace(roi_target=SimpleNamespace(busy=kind == "chat_cv")))}
    elif kind == "queued_provider":
        panel._auto_tune_request_dispatcher = SimpleNamespace(active_count=0, queued_count=1)
    elif kind == "legacy_thread":
        panel.findChildren = lambda kind: [SimpleNamespace(_thread=SimpleNamespace(isRunning=lambda: True))]


@pytest.mark.parametrize("kind", ["cv", "provider", "transport", "awaiting_description",
                                 "background_draining", "pending_description", "chat_provider",
                                 "chat_waiter", "chat_cv", "queued_provider", "legacy_thread"])
def test_install_rejects_unowned_pending_or_running_work_without_mutation(owner, kind):
    make_busy(owner.panel, kind)
    with pytest.raises(ValueError, match="idle CV and description"):
        AutomaticRegionScope(owner).install()
    assert owner.panel.mw.settings_manager.get_setting(ENABLED) is True
    assert owner.panel.auto_tune_new_regions_chk.isChecked()
    assert owner.panel.mw.settings_manager.writes == []
    assert owner.deferred == []


def test_close_requires_drain_and_lifo_settings_restore(owner):
    scope = AutomaticRegionScope(owner).install()
    owner.panel.new_region_auto_tune.pending["request-A"] = object()
    with pytest.raises(RuntimeError, match="Drain CV work"):
        scope.close()
    assert scope.installed and not scope.settings.get_setting(ENABLED)
    owner.panel.new_region_auto_tune.pending.clear()
    overlay = Settings(False)
    owner.panel.auto_tune_settings_manager = overlay
    with pytest.raises(RuntimeError, match="later playback settings"):
        scope.close()
    assert overlay.writes == []
    assert scope.installed and not scope.settings.get_setting(ENABLED)
    del owner.panel.auto_tune_settings_manager
    scope.close()
    assert scope.settings.get_setting(ENABLED) is True
    assert owner.panel.auto_tune_new_regions_chk.isChecked()


def test_restores_checkbox_state_separately_and_rejects_double_install(owner):
    owner.panel.mw.settings_manager.values[ENABLED] = False
    scope = AutomaticRegionScope(owner).install()
    with pytest.raises(ValueError, match="already installed"):
        scope.install()
    scope.close()
    assert scope.settings.get_setting(ENABLED) is False
    assert owner.panel.auto_tune_new_regions_chk.isChecked()
    assert scope.settings.writes == []
