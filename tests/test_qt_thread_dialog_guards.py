from pathlib import Path
from types import SimpleNamespace

import numpy as np

import utils.qt_threading as qt_threading


def test_qt_gui_thread_guard_rejects_worker_thread(monkeypatch):
    gui_thread = object()
    worker_thread = object()
    captured = []

    monkeypatch.setattr(
        qt_threading,
        "QCoreApplication",
        SimpleNamespace(instance=lambda: SimpleNamespace(thread=lambda: gui_thread)),
    )
    monkeypatch.setattr(
        qt_threading,
        "QThread",
        SimpleNamespace(currentThread=lambda: worker_thread),
    )

    assert qt_threading.is_qt_gui_thread() is False
    assert (
        qt_threading.require_qt_gui_thread(
            "show test dialog",
            SimpleNamespace(error=lambda *args: captured.append(args)),
        )
        is False
    )
    assert captured
    assert "show test dialog" in captured[0][1]


def test_sam_setting_threads_use_qobject_slots_for_dialog_completion():
    text = Path("gui/cv_settings_tabs/models_tab.py").read_text(encoding="utf-8")

    assert "thread.finished.connect(_finish)" not in text
    assert "self._on_sam_provision_finished" in text
    assert "@Slot(str, bool, str, str)\n    def _on_sam_provision_finished" in text
    assert "Qt.ConnectionType.QueuedConnection" in text


def test_sam_preloader_worker_callbacks_use_qobject_receiver_slots():
    text = Path("screen_selector/cv/methods/core/model_preloader.py").read_text(
        encoding="utf-8"
    )

    assert "class SAMPreloader(QObject)" in text
    assert "thread.finished.connect(self._on_thread_finished, Qt.ConnectionType.QueuedConnection)" in text
    assert "@Slot()\n    def _on_thread_finished" in text
    assert "if not thread.wait(0):" in text
    assert "ticket.cancelled.is_set()" in text


def test_text_ocr_dialog_is_skipped_off_gui_thread(monkeypatch):
    import screen_selector.cv.methods.text_ocr.method as method_module

    panel = SimpleNamespace(
        metrics_label=SimpleNamespace(setText=lambda _value: None),
        window=lambda: None,
    )

    monkeypatch.setattr(method_module, "is_qt_gui_thread", lambda: False)
    monkeypatch.setattr(method_module, "require_qt_gui_thread", lambda *_args: False)
    monkeypatch.setattr(
        method_module,
        "run_text_ocr",
        lambda *_args, **_kwargs: (
            None,
            None,
            {"error": "Tesseract not found"},
            None,
        ),
    )

    result = method_module.TextOCRCVMethod().run(
        panel,
        np.zeros((8, 8, 3), dtype=np.uint8),
        {},
    )

    assert result.metrics["error"] == "Tesseract not found"


def test_yolo_error_dialog_is_skipped_off_gui_thread(monkeypatch):
    import screen_selector.cv.methods.seg_yolo.method as method_module

    monkeypatch.setattr(method_module, "require_qt_gui_thread", lambda *_args: False)

    method_module.YoloSegCVMethod()._show_error(
        SimpleNamespace(),
        "missing.pt",
        "not found",
    )


def test_vosk_manager_loads_without_dialog_off_gui_thread(monkeypatch):
    import voice_control.utils.vosk_model_loader as loader

    fake_model = object()
    fake_recognizer = object()

    monkeypatch.setattr(loader, "is_qt_gui_thread", lambda: False)
    monkeypatch.setattr(loader, "require_qt_gui_thread", lambda *_args: False)
    monkeypatch.setattr(
        loader.VoskModelTester,
        "validate_model_path",
        staticmethod(lambda _path: (True, "")),
    )
    monkeypatch.setattr(
        loader.VoskModelTester,
        "test_model_loading",
        staticmethod(
            lambda *_args, **_kwargs: (_ for _ in ()).throw(
                AssertionError("Vosk loading dialog must not run off the GUI thread")
            )
        ),
    )
    monkeypatch.setattr(loader, "Model", lambda _path: fake_model)
    monkeypatch.setattr(
        loader,
        "KaldiRecognizer",
        lambda _model, _sample_rate: fake_recognizer,
    )

    loader.VoskModelManager._instance = None
    manager = loader.VoskModelManager()

    assert manager.load_model("C:/models/vosk", show_dialog=True) is True
    assert manager.current_model is fake_model
    assert manager.current_recognizer is fake_recognizer
