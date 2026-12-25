from copy import deepcopy
from threading import RLock
from types import SimpleNamespace

from application_test_lab.journeys.save_context import (
    FIELDS,
    capture_save_context,
    preserve_save_context,
)


class _DeliveryProfile:
    def __init__(self, payload):
        self.payload = dict(payload)

    def to_dict(self):
        return dict(self.payload)


class _DeliveryState:
    def __init__(self, payload):
        self.profile = _DeliveryProfile(payload)

    def restore(self, payload):
        self.profile = _DeliveryProfile(payload)


class _Manager:
    def __init__(self):
        self._save_lock = RLock()
        self._autosave_generation = 7
        for index, name in enumerate(FIELDS):
            setattr(self, name, {"field": index})
        self.current_project_dir = "original-dir"
        self.current_project_id = "original-id"
        self.cv_delivery_state = _DeliveryState({"mode": "original"})


class _Handler:
    def __init__(self, manager):
        self.manager = manager
        self.profile = {"destination": "original"}
        self.last_exported_script_path = "original.py"

    def get_save_profile(self):
        return deepcopy(self.profile)

    def set_save_profile(self, profile, *, persist_user_settings):
        assert persist_user_settings is False
        self.profile = deepcopy(profile)
        self.manager.current_save_profile_payload = deepcopy(profile)


class _Selector:
    def __init__(self):
        self.canvas_controller = SimpleNamespace(
            data_manager=_Manager(),
            current_project_file_path="original.json",
            current_project_name="Original",
        )
        self.action_handler = _Handler(self.canvas_controller.data_manager)
        self.labels = []

    def refresh_project_identity(self):
        self.labels.append(self.canvas_controller.current_project_name)


class _Audit:
    def __init__(self):
        self.watches = []

    def watch(self, name, callback):
        self.watches.append((name, callback))


class _Execution:
    def __init__(self):
        self.selector = _Selector()
        self.canvas = self.selector.canvas_controller
        self.audit = _Audit()
        self.deferred = []

    def defer(self, callback):
        self.deferred.append(callback)


def _mutate(ex):
    manager = ex.canvas.data_manager
    manager.current_project_dir = "fixture-dir"
    manager.current_project_id = "fixture-id"
    manager.current_save_profile_payload = {"fixture": True}
    manager.cv_delivery_state.profile = _DeliveryProfile({"mode": "fixture"})
    ex.canvas.current_project_file_path = "fixture.json"
    ex.canvas.current_project_name = "Fixture"
    ex.selector.action_handler.profile = {"destination": "fixture"}
    ex.selector.action_handler.last_exported_script_path = "fixture.py"


def test_capture_save_context_restores_all_owners_and_supersedes_autosave():
    ex = _Execution()
    snapshot = capture_save_context(ex)
    _mutate(ex)
    before = ex.canvas.data_manager._autosave_generation

    snapshot.restore()

    manager = ex.canvas.data_manager
    assert manager._autosave_generation == before + 1
    assert manager.current_project_dir == "original-dir"
    assert manager.current_project_id == "original-id"
    assert manager.current_save_profile_payload == {"field": 5}
    assert ex.canvas.current_project_file_path == "original.json"
    assert ex.canvas.current_project_name == "Original"
    assert ex.selector.action_handler.get_save_profile() == {"destination": "original"}
    assert ex.selector.action_handler.last_exported_script_path == "original.py"
    assert manager.cv_delivery_state.profile.to_dict() == {"mode": "original"}
    assert ex.selector.labels == ["Original"]


def test_preserve_save_context_keeps_existing_api_and_registers_once():
    ex = _Execution()
    first = preserve_save_context(ex)
    second = preserve_save_context(ex)

    assert first is second
    assert len(ex.deferred) == 1
    assert ex.audit.watches[0][0] == "save_destination"
