from types import SimpleNamespace

from screen_selector.cv.history import integration


class _Label:
    def __init__(self) -> None:
        self._text = ""

    def setText(self, text: str) -> None:
        self._text = text

    def text(self) -> str:
        return self._text


def test_metrics_status_retranslates_without_replaying_cv_state(monkeypatch):
    language = {"code": "ru"}
    monkeypatch.setattr(
        integration.QCoreApplication,
        "translate",
        lambda _context, source: f"{language['code']}:{source}",
    )
    panel = SimpleNamespace(metrics_label=_Label())

    integration._set_translated_metrics_status(
        panel,
        "Не удалось восстановить превью шагов: {error}",
        error="boom",
    )
    assert panel.metrics_label.text().startswith("ru:")

    language["code"] = "zh"
    assert integration.retranslate_metrics_status(panel) is True
    assert panel.metrics_label.text() == (
        "zh:Не удалось восстановить превью шагов: boom"
    )


def test_metrics_status_does_not_overwrite_newer_runtime_message(monkeypatch):
    monkeypatch.setattr(
        integration.QCoreApplication,
        "translate",
        lambda _context, source: f"translated:{source}",
    )
    panel = SimpleNamespace(metrics_label=_Label())
    integration._set_translated_metrics_status(panel, "Старый статус")
    panel.metrics_label.setText("runtime status")

    assert integration.retranslate_metrics_status(panel) is False
    assert panel.metrics_label.text() == "runtime status"



def test_mode_status_retains_translation_context(monkeypatch):
    from screen_selector.cv.panel.mode import _set_metrics_text_safely
    language = {"code": "ru"}
    monkeypatch.setattr(integration.QCoreApplication, "translate",
                        lambda context, source: f"{language['code']}:{context}:{source}")
    panel = SimpleNamespace(metrics_label=_Label())
    source = "Цепочка пуста. Добавьте или включите хотя бы один шаг."
    _set_metrics_text_safely(panel, source)
    language["code"] = "en"
    assert integration.retranslate_metrics_status(panel)
    assert panel.metrics_label.text() == f"en:CVPanelMode:{source}"


def test_preset_retranslation_preserves_user_selection_without_apply(qtbot, monkeypatch):
    from PySide6.QtWidgets import QComboBox
    from screen_selector.cv.presets import manager
    combo = QComboBox()
    qtbot.addWidget(combo)
    combo.addItems(["Нет", "My preset"])
    combo.setCurrentIndex(1)
    changes = []
    combo.currentTextChanged.connect(changes.append)
    monkeypatch.setattr(manager.QCoreApplication, "translate", lambda context, source: "None")
    manager.retranslate_presets(SimpleNamespace(preset_box=combo))
    assert combo.itemText(0) == "None"
    assert combo.currentIndex() == 1
    assert combo.currentText() == "My preset"
    assert changes == []
    combo.setCurrentIndex(0)
    changes.clear()
    monkeypatch.setattr(manager.QCoreApplication, "translate", lambda context, source: "无")
    manager.retranslate_presets(SimpleNamespace(preset_box=combo))
    assert combo.currentText() == "无"
    assert changes == []


def test_roi_status_retranslation_only_updates_display(qtbot, monkeypatch):
    from PySide6.QtCore import QObject
    from PySide6.QtWidgets import QLabel, QPushButton, QCheckBox, QWidget
    from screen_selector.selector.application.canvas.presentations.roi_source_router import (
        CanvasRoiSourceRouter, RoiSourceDescriptor, CanvasPresentationStatus,
    )
    owner = QWidget()
    qtbot.addWidget(owner)
    label = QLabel(owner)
    apply = QPushButton(owner)
    full_image = QCheckBox(owner)
    full_image.setChecked(True)
    router = CanvasRoiSourceRouter.__new__(CanvasRoiSourceRouter)
    QObject.__init__(router, owner)
    router._panel = SimpleNamespace(roi_source_status_label=label, apply_btn=apply,
                                   apply_to_full_image_chk=full_image)
    descriptor = RoiSourceDescriptor(False, presentation_id="source", code="presentation_not_ready",
                                     message="The active presentation is unavailable; ROI CV is blocked.")
    router._descriptor = descriptor
    router._presentations = SimpleNamespace(frame=lambda _: SimpleNamespace(status=CanvasPresentationStatus.UNAVAILABLE))
    router._stable_key = "unchanged"
    calls = []
    router.input_changed.connect(calls.append)
    monkeypatch.setattr(router, "_resolve_descriptor", lambda: (_ for _ in ()).throw(AssertionError("must not resolve input")))
    language = {"code": "en"}
    monkeypatch.setattr(CanvasRoiSourceRouter, "tr", lambda self, text: f"{language['code']}:{text}")
    router.retranslate_ui()
    assert label.text().startswith("en:ROI blocked")
    language["code"] = "zh"
    router.retranslate_ui()
    assert label.text().startswith("zh:ROI blocked")
    assert "zh:unavailable" in label.text()
    assert router._descriptor is descriptor
    assert router._stable_key == "unchanged"
    assert calls == []
    assert apply.isEnabled()
    assert full_image.isChecked()
