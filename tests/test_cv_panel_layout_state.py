from types import SimpleNamespace

from screen_selector.cv.panel.layout_state import (
    PANEL_LAYOUT_KEY,
    valid_panel_layout,
)
from screen_selector.cv.panel.settings_access import (
    load_cv_panel_layout_for_panel,
    save_cv_panel_layout_for_panel,
)
from screen_selector.cv.settings_schema import CV_LOCAL_STATE_DEFAULTS, get_cv_provider
from settings_core.issues import get_settings_issue_reporter


class _FakeSettingsManager:
    def __init__(self, values=None):
        self.values = dict(values or {})
        self.saved = {}

    def get_setting(self, key, default=None, expected_type=None):
        value = self.values.get(key, default)
        if expected_type is not None and value is not None:
            return expected_type(value)
        return value

    def set_setting(self, key, value):
        self.saved[key] = value
        self.values[key] = value
        return True


class _BrokenSettingsManager:
    def get_setting(self, *_args, **_kwargs):
        raise RuntimeError("settings read failed")


def _panel(manager):
    return SimpleNamespace(mw=SimpleNamespace(settings_manager=manager))


def test_layout_provider_is_local_state_with_empty_default():
    spec = next(item for item in get_cv_provider().specs if item.key == PANEL_LAYOUT_KEY)
    assert spec.scope == "local_state"
    assert spec.default == {}
    assert spec.validator is not None
    assert CV_LOCAL_STATE_DEFAULTS["cv_panel"]["layout"] == {}


def test_layout_state_valid_roundtrip():
    manager = _FakeSettingsManager()
    payload = {
        "sections": {"capture": "open", "diagnostics": "collapsed"},
        "heights": {"pipeline": 600, "preview": 320},
        "columns": [900, 450],
        "arrangement": "columns",
    }
    assert valid_panel_layout(payload)
    assert save_cv_panel_layout_for_panel(_panel(manager), payload)
    assert load_cv_panel_layout_for_panel(_panel(manager)) == payload


def test_layout_state_rejects_unknown_and_nested_invalid_data():
    assert not valid_panel_layout({"unknown": 1})
    assert not valid_panel_layout({"sections": {"nope": "open"}})
    assert not valid_panel_layout({"sections": {"capture": "visible"}})
    assert not valid_panel_layout({"heights": {"pipeline": True}})
    assert not valid_panel_layout({"columns": [1, 2, 3]})
    assert not valid_panel_layout({"arrangement": "free"})
    assert not valid_panel_layout({"sections": None})
    assert not valid_panel_layout({"heights": None})
    assert not valid_panel_layout({"columns": None})
    assert not valid_panel_layout({"arrangement": None})
    assert not valid_panel_layout({"sections": {"capture": []}})
    assert not valid_panel_layout({"arrangement": {}})


def test_layout_spec_rejects_invalid_payload_type():
    from settings_core.schema import SettingsValidationError

    spec = next(item for item in get_cv_provider().specs if item.key == PANEL_LAYOUT_KEY)
    try:
        spec.validate({"sections": {"capture": []}})
    except SettingsValidationError:
        pass
    else:
        raise AssertionError("invalid layout payload was accepted")


def test_layout_save_rejects_invalid_payload_without_write():
    manager = _FakeSettingsManager()
    assert not save_cv_panel_layout_for_panel(
        _panel(manager), {"arrangement": {}}
    )
    assert manager.saved == {}


def test_invalid_loaded_layout_reports_issue_and_falls_back():
    reporter = get_settings_issue_reporter()
    reporter.clear()
    result = load_cv_panel_layout_for_panel(
        _panel(_FakeSettingsManager({PANEL_LAYOUT_KEY: {"heights": {"pipeline": False}}}))
    )
    assert result == {}
    assert PANEL_LAYOUT_KEY in {issue.key for issue in reporter.issues()}


def test_layout_backend_failure_reports_issue_and_uses_default():
    reporter = get_settings_issue_reporter()
    reporter.clear()
    assert load_cv_panel_layout_for_panel(_panel(_BrokenSettingsManager())) == {}
    assert reporter.issues()
