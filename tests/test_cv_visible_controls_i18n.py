from dataclasses import asdict

from PySide6.QtCore import QCoreApplication, QEvent, QTranslator
from PySide6.QtWidgets import QWidget

from screen_selector.cv.auto_tune import method_settings
from screen_selector.cv.pipeline.ui.editor_widget import PipelineEditor


class _VisibleTranslator(QTranslator):
    def __init__(self, locale):
        super().__init__()
        self.locale = locale

    def translate(self, context, source, disambiguation=None, n=-1):
        texts = {
            ("MethodSettingsAutoTune", "Подобрать VLM"): ("Tune with VLM", "使用 VLM 调优"),
            ("PipelineEditor", "VLM-сборка"): ("VLM build", "VLM 构建"),
            ("PipelineEditor", "VLM + голос"): ("VLM + voice", "VLM + 语音"),
            ("PipelineEditor", "Шаблоны схем: {name}"): ("Workflow templates: {name}", "流程模板：{name}"),
            ("PipelineEditorPresets", "Текущий"): ("Current", "当前"),
        }
        pair = texts.get((context, source))
        return pair[self.locale] if pair else ""


def test_vlm_and_template_language_change_preserves_state(qtbot, monkeypatch, qapp):
    monkeypatch.setattr(PipelineEditor, "_load_initial", lambda self: None)
    owner = QWidget()
    qtbot.addWidget(owner)
    owner._auto_tune_prompt_mode = "off"
    owner._auto_tune_prompt_text = "keep this prompt"
    owner._auto_tune_prompt_revision = 7
    editor = PipelineEditor(owner)
    editor.preset_box.blockSignals(True)
    editor.preset_box.clear()
    editor.preset_box.addItem("Текущий", None)
    editor.preset_box.addItem("My saved workflow", {"name": "My saved workflow", "builtin": False})
    editor.preset_box.setCurrentIndex(1)
    editor.preset_box.blockSignals(False)
    editor.pipeline_vlm_btn.setEnabled(False)
    original_spec = asdict(editor.get_spec())
    changes = []
    editor.changed.connect(lambda: changes.append("changed"))
    editor.preset_box.currentIndexChanged.connect(lambda _: changes.append("preset"))
    monkeypatch.setattr(editor, "_schedule_pipeline_save", lambda: changes.append("save"))
    monkeypatch.setattr(editor, "_on_pipeline_vlm_build_clicked", lambda: changes.append("run"))
    monkeypatch.setattr(method_settings, "is_method_auto_tune_supported", lambda *args: True)
    tune = method_settings.MethodAutoTuneControls(
        panel=owner, mode_getter=lambda: "canny", current_params_getter=lambda: {"threshold1": 51},
        apply_params=lambda _: changes.append("apply"), parent=owner,
    )
    tune._auto_tune_prompt_mode = "pinned"
    tune._auto_tune_prompt_text = "keep tuning prompt"
    tune._auto_tune_prompt_revision = 9
    tune.auto_tune_btn.setEnabled(False)  # A running request owns this state.
    for locale, title, current, build in (
        (0, "Tune with VLM", "Current", "VLM build"),
        (1, "使用 VLM 调优", "当前", "VLM 构建"),
    ):
        translator = _VisibleTranslator(locale)
        qapp.installTranslator(translator)
        try:
            QCoreApplication.sendEvent(tune, QEvent(QEvent.Type.LanguageChange))
            QCoreApplication.sendEvent(editor, QEvent(QEvent.Type.LanguageChange))
            assert tune.auto_tune_btn.text() == title
            assert tune.auto_tune_btn.accessibleName() == title
            assert not tune.auto_tune_btn.isEnabled()
            assert (tune._auto_tune_prompt_mode, tune._auto_tune_prompt_text, tune._auto_tune_prompt_revision) == ("pinned", "keep tuning prompt", 9)
            assert editor.preset_box.itemText(0) == current
            assert editor.preset_box.currentIndex() == 1
            assert editor.preset_box.currentText() == "My saved workflow"
            assert "My saved workflow" in editor.presets_group._toggle.text()
            assert "Шаблоны схем" not in editor.presets_group._toggle.text()
            assert editor.pipeline_vlm_btn.text() == build
            assert not editor.pipeline_vlm_btn.isEnabled()
            assert (owner._auto_tune_prompt_mode, owner._auto_tune_prompt_text, owner._auto_tune_prompt_revision) == ("off", "keep this prompt", 7)
            assert asdict(editor.get_spec()) == original_spec
            assert changes == []
        finally:
            qapp.removeTranslator(translator)
