from types import SimpleNamespace

import pytest

from screen_selector.cv.methods.core.types import CVFrame
from screen_selector.cv.methods.seg_yolo import method as yolo_method
from screen_selector.cv.panel import apply_handler


def test_yolo_settings_opener_selects_registered_page(monkeypatch):
    from PySide6.QtWidgets import QApplication, QWidget

    app = QApplication.instance() or QApplication([])
    selected = []
    shown = []

    class _FakeMainWindow(QWidget):
        def _page_index_for_attr(self, attr):
            assert attr == "yolo_models_tab"
            return 5

        def _select_page_index(self, index):
            selected.append(index)

        def show(self):
            shown.append(True)

    window = _FakeMainWindow()
    monkeypatch.setattr("gui.main_window.MainWindow", _FakeMainWindow)

    yolo_method._open_yolo_models_tab(None)

    assert app is QApplication.instance()
    assert selected == [5]
    assert shown == [True]
    window.close()


@pytest.mark.parametrize("error,label,target", [
    ("Model file not found: /models/yolov8n-seg.pt", "Открыть настройки YOLO", "models"),
    ("ultralytics not installed", "Открыть ML-зависимости", "ml.runtime"),
    ("CUDA out of memory", None, None),
])
def test_finalize_apply_yolo_error_offers_matching_settings(monkeypatch, error, label, target):
    captured = {}
    opened = []
    monkeypatch.setattr(apply_handler, "_refresh_outputs_bar_safely", lambda *_a, **_k: None)
    monkeypatch.setattr(apply_handler, "clear_overlay", lambda *_a, **_k: None)
    monkeypatch.setattr(
        apply_handler, "_show_apply_warning_dialog",
        lambda _panel, **kwargs: captured.update(kwargs),
    )
    monkeypatch.setattr(yolo_method, "_open_yolo_models_tab", lambda _panel: opened.append("models"))
    monkeypatch.setattr(
        yolo_method, "open_runtime_dependency_settings_from_panel",
        lambda _panel, component_id: opened.append(component_id),
    )
    panel = SimpleNamespace(
        preview=SimpleNamespace(clear=lambda: None),
        metrics_label=SimpleNamespace(setText=lambda _text: None),
        result_ready=SimpleNamespace(emit=lambda *_a, **_k: None),
    )

    apply_handler.finalize_apply(
        panel, CVFrame(metrics={"error": error}), "Seg-YOLO",
        force_save=True, show_warning_dialogs=True,
    )

    assert captured["text"] == error
    assert captured["action_label"] == label
    if target is None:
        assert captured["action_callback"] is None
    else:
        captured["action_callback"]()
        assert opened == [target]
