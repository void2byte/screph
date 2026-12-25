from types import SimpleNamespace

import numpy as np

from screen_selector.cv.panel import params


class _FakeMessageBox:
    class Icon:
        Question = object()

    class ButtonRole:
        AcceptRole = object()
        ActionRole = object()
        DestructiveRole = object()

    def __init__(self, _parent):
        self.buttons = []

    def setIcon(self, _icon):
        pass

    def setWindowTitle(self, _title):
        pass

    def setText(self, _text):
        pass

    def addButton(self, text, _role):
        button = object()
        self.buttons.append((text, button))
        return button

    def setDefaultButton(self, _button):
        pass

    def exec(self):
        pass

    def clickedButton(self):
        return self.buttons[1][1]


def test_add_as_new_mask_intent_is_bound_to_apply_request(monkeypatch):
    apply_calls = []
    panel = SimpleNamespace(
        _params_dirty=True,
        last_roi=np.zeros((4, 4, 3), dtype=np.uint8),
        apply=lambda **kwargs: apply_calls.append(kwargs),
    )
    monkeypatch.setattr(params, "QMessageBox", _FakeMessageBox)

    params.apply_or_save_if_dirty(panel, parent=None)

    assert apply_calls == [{"force_save": True, "save_mask_as_new": True}]
    assert not hasattr(panel, "result_ready")


def test_simplified_dirty_departure_dispatches_saved_run_without_dialog(monkeypatch):
    apply_calls = []
    panel = SimpleNamespace(
        _params_dirty=True,
        last_roi=np.zeros((4, 4, 3), dtype=np.uint8),
        mw=SimpleNamespace(settings_manager=SimpleNamespace(
            get_setting=lambda *_args, **_kwargs: True,
        )),
        apply=lambda **kwargs: apply_calls.append(kwargs),
    )
    monkeypatch.setattr(params, "get_current_algo_ui_mode", lambda _: "single_method")
    monkeypatch.setattr(params, "QMessageBox", lambda *_args: (_ for _ in ()).throw(
        AssertionError("simplified departure must not create a confirmation dialog")
    ))

    params.apply_or_save_if_dirty(panel, parent=None)

    assert apply_calls == [{"force_save": True, "show_warning_dialogs": False, "automatic": True}]
    # Dispatch is not evidence of persistence; the result owner clears dirty.
    assert panel._params_dirty


def test_simplified_departure_reuses_current_saved_request_without_invalidation():
    panel = SimpleNamespace(
        _params_dirty=True,
        last_roi=np.zeros((4, 4, 3), dtype=np.uint8),
        mw=SimpleNamespace(settings_manager=SimpleNamespace(get_setting=lambda *_args, **_kwargs: True)),
        automatic_compute=SimpleNamespace(revision=4, invalidate=lambda: (_ for _ in ()).throw(
            AssertionError("current saved request must remain valid")
        )),
        current_selection_context_token=lambda: SimpleNamespace(stable_key="ctx"),
        context_ports=SimpleNamespace(settings=None, jobs=SimpleNamespace(active_request=SimpleNamespace(
            force_save=True, automatic_revision=4, context_revision="ctx",
        ))),
    )
    params.apply_or_save_if_dirty(panel, parent=None)
    assert panel._params_dirty
