from screen_selector.capture.settings.frame_bound_settings_access import (
    FRAME_BOUND_GEOMETRY_CHANGE_POLICY_KEY,
    FrameBoundGeometrySettings,
)
from screen_selector.cv.context_settings import (
    CVSelectionContextSettings,
    GEOMETRY_COMMIT_POLICY_KEY,
    STALE_RESULT_POLICY_KEY,
)
from screen_selector.cv.settings_schema import get_cv_provider
from screen_selector.capture.settings_schema import get_capture_provider


class _Settings:
    def __init__(self, values=None):
        self.values = dict(values or {})

    def get_setting(self, key, default=None, expected_type=None):
        value = self.values.get(key, default)
        if expected_type is not None and not isinstance(value, expected_type):
            raise TypeError(key)
        return value

    def set_setting(self, key, value):
        self.values[key] = value
        return True


def test_context_policy_settings_are_declared_by_owning_providers():
    cv_keys = {spec.key for spec in get_cv_provider().specs}
    capture_keys = {spec.key for spec in get_capture_provider().specs}
    assert GEOMETRY_COMMIT_POLICY_KEY in cv_keys
    assert STALE_RESULT_POLICY_KEY in cv_keys
    assert FRAME_BOUND_GEOMETRY_CHANGE_POLICY_KEY in capture_keys


def test_context_policy_settings_load_and_persist():
    backend = _Settings(
        {
            GEOMETRY_COMMIT_POLICY_KEY: "refresh_current",
            STALE_RESULT_POLICY_KEY: "clear",
            FRAME_BOUND_GEOMETRY_CHANGE_POLICY_KEY: "restart",
        }
    )
    cv = CVSelectionContextSettings.load(backend)
    capture = FrameBoundGeometrySettings.load(backend)
    assert cv.geometry_commit_policy == "refresh_current"
    assert cv.stale_result_policy == "clear"
    assert capture.geometry_change_policy == "restart"

    CVSelectionContextSettings("mark_stale", "keep_marked").persist(backend)
    FrameBoundGeometrySettings("stop").persist(backend)
    assert backend.values[GEOMETRY_COMMIT_POLICY_KEY] == "mark_stale"
    assert backend.values[STALE_RESULT_POLICY_KEY] == "keep_marked"
    assert backend.values[FRAME_BOUND_GEOMETRY_CHANGE_POLICY_KEY] == "stop"

