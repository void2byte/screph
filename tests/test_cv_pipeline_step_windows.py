from types import SimpleNamespace

from screen_selector.cv.pipeline.ui.editor_step_windows import close_step_settings_window


class _BrokenWindow:
    def close(self):
        raise RuntimeError("close failed")


def test_close_step_settings_window_removes_registry_entry_even_if_close_fails():
    editor = SimpleNamespace(_step_settings_windows={"s1": _BrokenWindow()})

    close_step_settings_window(editor, "s1")

    assert editor._step_settings_windows == {}
