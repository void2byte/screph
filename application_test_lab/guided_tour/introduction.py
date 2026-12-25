"""Large, recorded introduction shared by every demonstration entry point."""
from PySide6.QtCore import QCoreApplication, QEvent, Qt, Signal
from PySide6.QtWidgets import QDialog, QLabel, QPushButton, QVBoxLayout
from ..demonstrations import DEMONSTRATIONS
from ..demonstration_speech import description_speech
from ..demo_script_runtime import run_scene, scene_values


class DemoIntroduction(QDialog):
    description_finished = Signal()
    def __init__(self, title, description, parent=None, *, show_description=False):
        super().__init__(parent)
        self._title, self._description = title, description
        self.setObjectName("demoIntroductionDialog")
        self.setModal(False)
        self.setWindowTitle(self.tr("Описание задачи"))
        self.resize(960, 600)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(48, 40, 48, 40)
        layout.setSpacing(24)
        self.eyebrow = QLabel(self)
        self.eyebrow.setObjectName("demoIntroductionEyebrow")
        layout.addWidget(self.eyebrow)
        self.title_label = QLabel(title, self)
        self.title_label.setObjectName("demoIntroductionTitle")
        font = self.title_label.font()
        font.setPointSize(26)
        font.setBold(True)
        self.title_label.setFont(font)
        self.title_label.setWordWrap(True)
        self.description_label = QLabel(description, self)
        self.description_label.setObjectName("demoIntroductionDescription")
        font.setPointSize(17)
        font.setBold(False)
        self.description_label.setFont(font)
        self.description_label.setWordWrap(True)
        for label in (self.eyebrow, self.title_label, self.description_label):
            label.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.title_label)
        layout.addWidget(self.description_label)
        self.description_label.setVisible(show_description)
        layout.addStretch()
        self.cancel_button = QPushButton(self.tr("Отменить"), self)
        self.cancel_button.setObjectName("demoIntroductionCancel")
        layout.addWidget(self.cancel_button, 0, Qt.AlignmentFlag.AlignRight)
        self.retranslate_ui()

    def retranslate_ui(self):
        self.setWindowTitle(self.tr("Описание задачи"))
        self.eyebrow.setText(self.tr("SCREPH"))
        self.title_label.setText(QCoreApplication.translate("ApplicationTestLabCatalog", self._title))
        self.description_label.setText(QCoreApplication.translate("ApplicationTestLabCatalog", self._description))
        self.cancel_button.setText(self.tr("Отменить"))

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange and hasattr(self, "cancel_button"):
            self.retranslate_ui()


def show_introduction(execution, scenario_id, *, settle, definition=None):
    """Cooperatively record a separate window before any presented actions."""
    # A film outside the demonstrations panel brings its own definition.
    definition = definition or next(d for d in DEMONSTRATIONS if d.scenario_id == scenario_id)
    description = definition.description
    # A chapter picked through the generic entry point must describe that chapter.
    chapter = execution.parameters.get("chapter", "all")
    if scenario_id == "demo.guided-tour" and chapter != "all":
        matching = next((d for d in DEMONSTRATIONS if d.chapter == chapter), None)
        if matching:
            definition, description = matching, matching.description
        elif hasattr(execution, "story"):
            entry = next(c for c in execution.story["chapters"] if c["id"] == chapter)
            description = "\n".join(s["title"] for s in execution.steps if s["id"] in execution.visible_ids)
            definition = type(definition)(scenario_id, entry.get("title", chapter), description)
    original_host = execution.host
    values = scene_values(execution, "introduction", {"title": QCoreApplication.translate('ApplicationTestLabCatalog', definition.title),
                          "visual_text": QCoreApplication.translate('ApplicationTestLabCatalog', description),
                          "speech_text": definition.speech_text or description_speech(description)})
    dialog = DemoIntroduction(
        values["title"], values["visual_text"], original_host,
        show_description=bool(execution.parameters.get("show_hints", False)),
    )
    if getattr(execution, "read_only", False):
        # The first-four launch explanation is a popup; the demonstration's own
        # introduction belongs to the borrowed window and creates no new host.
        dialog.setWindowFlags(Qt.WindowType.Widget)
        dialog.setAutoFillBackground(True)
        dialog.setGeometry(original_host.rect())
    dialog.cancel_button.clicked.connect(execution.cancel)
    dialog.rejected.connect(execution.cancel)
    recording = getattr(execution, "recording", None) or execution.annotation_recording
    execution.cursor.stop()
    execution.overlay.hide()
    dialog.show()
    dialog.raise_()
    execution.host = dialog
    try:
        yield settle(.15)
        recording.start_step({"id": "introduction"}, values["speech_text"], record=True)
        from ..demo_timing import emit_timing
        emit_timing(execution, "scene_ready", surface="introduction")
        def action():
            if (not execution.parameters.get("narration_enabled", False)
                    and execution.parameters.get("show_hints", False)):
                yield settle(execution.parameters.get("intro_seconds", 7))
        yield from run_scene(execution, "introduction", action, defaults=values,
                             present=lambda current: dialog.description_label.setText(current["visual_text"]),
                             caption=dialog.description_label.setText,
                             completed=dialog.description_finished.emit)
        if not dialog.grab().save(str(execution.output / "introduction.png")):
            raise RuntimeError("Could not save demonstration introduction")
        recording.end_step()
    finally:
        execution.host = original_host
        dialog.rejected.disconnect(execution.cancel)
        dialog.hide()
        dialog.deleteLater()
