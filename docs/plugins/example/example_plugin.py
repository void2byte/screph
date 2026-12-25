"""Runnable external contribution. No private application imports."""
from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QLabel, QPushButton, QVBoxLayout, QWidget
from mode_plugins.api import PluginHandle, PluginSpec, ProcessingPolicy


class InspectionWidget(QWidget):
    def __init__(self, host):
        super().__init__(host.parent)
        self.host = host
        self.closed = False
        self.label = QLabel(self)
        self.label.setWordWrap(True)
        self.button = QPushButton(self)
        self.button.setObjectName("exampleInspectSource")
        self.button.clicked.connect(self.inspect_source)
        layout = QVBoxLayout(self)
        layout.addWidget(self.label)
        layout.addWidget(self.button)
        self.retranslate()

    def retranslate(self):
        self.button.setText(self.tr("Read the source"))
        self.label.setText(self.tr("Source snapshot and the operations available to the plugin."))

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate()

    def inspect_source(self):
        if self.closed:
            return
        try:
            source = self.host.service("selector.authoring").capture()
            count = len(self.host.service("cv.authoring").catalog())
            self.label.setText(self.tr("Source: {w} × {h}. Operations available: {n}.").format(
                w=source["width"], h=source["height"], n=count))
        except (ValueError, RuntimeError) as error:
            self.label.setText(str(error))

    def shutdown(self):
        self.closed = True
        self.button.setEnabled(False)


def install(host):
    widget = InspectionWidget(host)
    handle = PluginHandle(shutdown=widget.shutdown)
    host.own_lifecycle(handle)
    host.add_widget(widget, slot="cv.header")
    return handle


def plugin():
    return PluginSpec(
        id="example.inspection", mode="gui_automation", context="inspection",
        title="Inspection", surface_id="example.inspection.workspace",
        policy=ProcessingPolicy(
            allowed_steps=frozenset({"preprocess_grayscale", "text_ocr", "template_match"}),
            hidden_surfaces=frozenset({"cv.diagnostics", "video.workspace"})),
        install=install,
    )
