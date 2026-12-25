from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QAction, QKeyEvent
from settings_core import JsonSettingsStore, SettingsRegistry, SettingsService
from ui_common.shortcut_service import ShortcutDefinition, ShortcutService
from ui_common.shortcut_settings import SHORTCUT_BINDINGS_KEY, get_shortcuts_provider


class SettingsAdapter:
    def __init__(self, path):
        registry = SettingsRegistry()
        registry.register_provider(get_shortcuts_provider())
        self.service = SettingsService(registry, JsonSettingsStore(str(path)))

    def get_setting(self, key, default=None, expected_type=None):
        return self.service.get(key, default)

    def set_setting(self, key, value):
        try:
            self.service.set(key, value)
            return True
        except OSError:
            return False


DEFINITIONS = (
    ShortcutDefinition("purpose", "Alt+1", ("selector.canvas", "selector.palette")),
    ShortcutDefinition("previous", "Shift+Q", ("selector.canvas", "selector.palette")),
    ShortcutDefinition("other_window", "Alt+1", ("settings",)),
)


def test_apply_rebinds_live_actions_and_clear_survives_reload(qapp, tmp_path):
    manager = SettingsAdapter(tmp_path / "keys.json")
    service = ShortcutService(manager, DEFINITIONS)
    action = QAction()
    service.bind(action, "purpose")
    bindings = service.bindings()
    bindings["purpose"] = "Alt+9"
    bindings["previous"] = ""
    assert service.apply(bindings) == (True, ())
    assert action.shortcut().toString() == "Alt+9"
    assert service.matches(
        "purpose",
        QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_9, Qt.KeyboardModifier.AltModifier),
    )
    reopened = ShortcutService(SettingsAdapter(tmp_path / "keys.json"), DEFINITIONS)
    assert reopened.bindings() == bindings
    assert not reopened.matches(
        "previous",
        QKeyEvent(
            QEvent.Type.KeyPress, Qt.Key.Key_Q, Qt.KeyboardModifier.ShiftModifier
        ),
    )


def test_conflicting_or_invalid_draft_never_reaches_storage(qapp, tmp_path):
    path = tmp_path / "keys.json"
    service = ShortcutService(
        SettingsAdapter(path),
        DEFINITIONS,
        reserved=(ShortcutDefinition("cancel", "Esc", ("selector",)),),
    )
    assert service.apply(service.bindings())[0]
    before = path.read_bytes()
    draft = service.bindings()
    draft["purpose"] = "Shift+Q"
    assert service.apply(draft)[1][0].reason == "conflict"
    draft["purpose"] = "Esc"
    assert service.apply(draft)[1][0].reason == "reserved"
    draft["purpose"] = "Ctrl+not-a-key"
    assert service.apply(draft)[1][0].reason == "invalid"
    assert path.read_bytes() == before


def test_invalid_saved_binding_reports_and_does_not_overwrite_file(
    qapp, tmp_path, caplog
):
    path = tmp_path / "keys.json"
    manager = SettingsAdapter(path)
    manager.set_setting(SHORTCUT_BINDINGS_KEY, {"purpose": "B", "previous": "B"})
    before = path.read_bytes()
    service = ShortcutService(manager, DEFINITIONS)
    assert service.sequence("purpose") == "Alt+1"
    assert "Invalid keyboard overrides" in caplog.text
    assert path.read_bytes() == before


def test_a_new_command_does_not_take_a_key_the_user_has_given_away(qapp, tmp_path, caplog):
    manager = SettingsAdapter(tmp_path / "keys.json")
    manager.set_setting(SHORTCUT_BINDINGS_KEY, {"purpose": "A", "other_window": "Ctrl+J"})
    service = ShortcutService(manager, (*DEFINITIONS, ShortcutDefinition("added", "A", ("selector.canvas",))))
    assert service.bindings() == {
        "purpose": "A", "previous": "Shift+Q", "other_window": "Ctrl+J", "added": ""}
    assert not service.load_issues and "Invalid keyboard overrides" not in caplog.text


def test_failed_persistence_follows_settings_session_state(qapp, tmp_path, monkeypatch):
    path = tmp_path / "keys.json"
    manager = SettingsAdapter(path)
    service = ShortcutService(manager, DEFINITIONS)
    service.apply(service.bindings())
    before = path.read_bytes()

    def fail(_payload):
        raise OSError("read-only settings")

    monkeypatch.setattr(manager.service.store, "save", fail)
    draft = service.bindings()
    draft["purpose"] = "Alt+9"
    assert service.apply(draft) == (False, ())
    assert service.persistence_failed
    assert service.sequence("purpose") == "Alt+9"
    assert path.read_bytes() == before


def test_deleted_action_is_not_called_on_next_rebind(qapp, tmp_path):
    import shiboken6

    service = ShortcutService(SettingsAdapter(tmp_path / "keys.json"), DEFINITIONS)
    action = QAction()
    service.bind(action, "purpose")
    shiboken6.delete(action)
    draft = service.bindings()
    draft["purpose"] = "Alt+9"
    assert service.apply(draft) == (True, ())


def test_partial_save_failure_requires_explicit_retry_and_clear_replaces_map(qapp, tmp_path, monkeypatch):
    """A later full-file save must not erase the earlier operation's failure."""
    import json

    path = tmp_path / "keys.json"
    manager = SettingsAdapter(path)
    service = ShortcutService(manager, DEFINITIONS)
    assert service.apply(service.bindings()) == (True, ())
    save = manager.service.store.save
    attempts = []

    def transient_failure(payload):
        attempts.append(payload)
        if len(attempts) == 1:
            raise OSError("transient publication failure")
        return save(payload)

    monkeypatch.setattr(manager.service.store, "save", transient_failure)
    draft = service.bindings()
    draft["purpose"] = "Alt+9"
    assert service.apply(draft, global_enabled=False) == (False, ())
    assert service.persistence_failed
    assert service.global_enabled is False
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["shortcuts"]["bindings"] == {"purpose": "Alt+9"}
    assert payload["shortcuts"]["global_enabled"] is False
    assert service.apply(service.defaults, global_enabled=True) == (True, ())
    assert not service.persistence_failed
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["shortcuts"]["bindings"] == {}
    assert payload["shortcuts"]["global_enabled"] is True
