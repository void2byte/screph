"""Large live image and the current method's existing parameter editor."""

from PySide6.QtCore import QEvent, QTimer, Qt
from PySide6.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea,
    QSplitter, QStyle, QToolButton, QVBoxLayout, QWidget,
)
from shiboken6 import isValid
from ui_common.close_on_outside_click import install_close_on_outside_click

from ..panel.constants import get_current_algo_mode_key, UI_MODE_PIPELINE_GRAPH, UI_MODE_PIPELINE_LINEAR, UI_MODE_SINGLE_METHOD
from ..panel.roles import CVPanelRole
from ..panel.params import auto_recalculate_result_enabled
from ..variant_lab.editor_scope import active_scope
from .preview_selection_controls import PreviewSelectionControls
from .result_image_view import ResultImageView


class ProcessingPreviewWindow(QWidget):
    def __init__(self, selection, origin=None, settings_dialog=None):
        self.selection = selection
        self.panel = selection.panel
        self._created_dialog = False
        self.settings_dialog = settings_dialog or self._resolve_settings_dialog()
        anchor = self.settings_dialog or (origin.window() if origin is not None else self.panel)
        super().__init__(anchor, Qt.WindowType.Window)
        self.setObjectName("cvProcessingPreviewWindow")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        install_close_on_outside_click(self)
        self._closed = False
        self._changing_presentation = False
        self._connections = []
        self._borrowed = None
        self._mode = selection.runtime_mode()
        self._stage_id = selection.active_stage_id()
        self._method_key = get_current_algo_mode_key(self.panel)
        self._roi_scope = selection._context()
        self._editor_binding = selection.authoring_binding()
        self._update_timer = QTimer(self)
        self._update_timer.setSingleShot(True)
        self._update_timer.setInterval(180)
        self._update_timer.timeout.connect(self._run_preview)

        root = QVBoxLayout(self)
        header = QHBoxLayout()
        self.title_label = QLabel(self)
        self.title_label.setTextFormat(Qt.TextFormat.PlainText)
        header.addWidget(self.title_label)
        self.selection_controls = PreviewSelectionControls(selection, self, include_open=False)
        header.addWidget(self.selection_controls, 1)
        self.fit_button = QPushButton(self)
        self.actual_button = QPushButton("100%", self)
        self.calculate_button = QPushButton(self)
        self.calculate_button.setObjectName("cvProcessingPreviewCalculate")
        self.fullscreen_button = QToolButton(self)
        self.fullscreen_button.setObjectName("cvProcessingPreviewFullscreen")
        self.close_button = QToolButton(self)
        self.close_button.setObjectName("cvPreviewPopupClose")
        self.close_button.setIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_TitleBarCloseButton))
        for button in (self.fit_button, self.actual_button, self.calculate_button, self.fullscreen_button, self.close_button):
            header.addWidget(button)
        root.addLayout(header)

        self.splitter = QSplitter(self)
        self.splitter.setChildrenCollapsible(False)
        self.viewer = ResultImageView(self.splitter)
        self.viewer.setObjectName("cvProcessingPreviewImage")
        self.splitter.addWidget(self.viewer)
        sidebar = QWidget(self.splitter)
        sidebar.setMinimumWidth(300)
        sidebar_layout = QVBoxLayout(sidebar)
        sidebar_layout.setContentsMargins(0, 0, 0, 0)
        self.settings_title = QLabel(sidebar)
        self.settings_title.setTextFormat(Qt.TextFormat.PlainText)
        self.settings_title.setWordWrap(True)
        sidebar_layout.addWidget(self.settings_title)
        self.settings_scroll = QScrollArea(sidebar)
        self.settings_scroll.setObjectName("cvProcessingPreviewSettings")
        self.settings_scroll.setWidgetResizable(True)
        self.settings_scroll.setFrameShape(QFrame.Shape.NoFrame)
        sidebar_layout.addWidget(self.settings_scroll, 1)
        self.status_label = QLabel(sidebar)
        self.status_label.setWordWrap(True)
        sidebar_layout.addWidget(self.status_label)
        self.splitter.addWidget(sidebar)
        self.splitter.setStretchFactor(0, 4)
        self.splitter.setStretchFactor(1, 1)
        root.addWidget(self.splitter, 1)
        self._install_settings()

        self._connect(selection.image_changed, self._set_image)
        self._connect(selection.changed, self._check_editing_target)
        self.close_button.clicked.connect(self.close)
        self.fit_button.clicked.connect(self.viewer.fit_image)
        self.actual_button.clicked.connect(self.viewer.actual_size)
        self.fullscreen_button.clicked.connect(self._toggle_fullscreen)
        self.calculate_button.clicked.connect(self._calculate_explicitly)
        self._set_image(selection.image, selection.empty_text)
        available = anchor.screen().availableGeometry()
        self.resize(available.width() * 9 // 10, available.height() * 9 // 10)
        self.splitter.setSizes([available.width() * 3 // 4, available.width() // 4])
        self.retranslate_ui()

    def _resolve_settings_dialog(self):
        mode, stage_id = self.selection.runtime_mode(), self.selection.active_stage_id()
        if getattr(self.panel, "panel_role", None) is CVPanelRole.PRESENTATION_FULL_IMAGE:
            return None
        if mode == UI_MODE_PIPELINE_LINEAR:
            from ..pipeline.ui.step_settings_dialog import StepSettingsDialog

            editor = self.panel.pipeline_linear_editor
            existing = editor._step_settings_windows.get(stage_id)
            if existing is not None and isValid(existing):
                return existing
            step = editor._get_step_by_id(stage_id)
            if step is not None:
                dialog = StepSettingsDialog(editor, step, parent=editor)
                editor._step_settings_windows[stage_id] = dialog
                dialog.finished.connect(lambda *_: editor._step_settings_windows.pop(stage_id, None))
                self._created_dialog = True
                return dialog
        elif mode == UI_MODE_PIPELINE_GRAPH:
            dialog = self.panel.pipeline_graph_editor._create_node_settings_dialog(stage_id)
            if dialog is not None:
                dialog.setModal(False)
                self._created_dialog = True
                return dialog
        return None

    def _connect(self, signal, slot):
        signal.connect(slot)
        self._connections.append((signal, slot))

    def _install_settings(self):
        dialog = self.settings_dialog
        if dialog is not None:
            editor = dialog.preview_settings
            self._connect(dialog.finished, self.close)
            if self._mode == UI_MODE_PIPELINE_GRAPH:
                self._connect(dialog.settings_changed, self._schedule_update)
            else:
                self._connect(self.panel.pipeline_linear_editor.changed, self._schedule_update)
        elif self._mode == UI_MODE_SINGLE_METHOD:
            editor = self.panel.method_params_editor
            if editor is not None:
                self._connect(editor.params_changed, self._schedule_update)
        elif getattr(self.panel, "panel_role", None) is CVPanelRole.PRESENTATION_FULL_IMAGE:
            owner = self.panel.pipeline_editor
            editor = owner.params_host
            self._connect(owner.changed, self._schedule_update)
        else:
            editor = None
        if editor is None:
            label = QLabel(self.tr("Выберите доступную операцию для изменения параметров"), self)
            label.setWordWrap(True)
            self.settings_scroll.setWidget(label)
            return
        parent = editor.parentWidget()
        layout = parent.layout()
        self._borrowed = editor, parent, layout, layout.indexOf(editor), editor.isHidden()
        layout.removeWidget(editor)
        self.settings_scroll.setWidget(editor)
        editor.show()

    def _restore_settings(self):
        if self._borrowed is None:
            return
        editor, parent, layout, index, was_hidden = self._borrowed
        self._borrowed = None
        self.settings_scroll.takeWidget()
        if isValid(editor) and isValid(parent) and isValid(layout):
            editor.setParent(parent)
            layout.insertWidget(index, editor)
            editor.setVisible(not was_hidden)

    def _check_editing_target(self):
        # A result-view choice never changes the editor being tuned.
        if (self.selection.runtime_mode() != self._mode
                or self.selection.authoring_binding() != self._editor_binding
                or self.selection.active_stage_id() != self._stage_id
                or (self._mode == UI_MODE_SINGLE_METHOD and get_current_algo_mode_key(self.panel) != self._method_key)):
            self.close()

    def _set_image(self, image, text):
        self.viewer.set_image(image, empty_text=text, preserve_view=True)

    def _schedule_update(self, *_args):
        if not self._closed:
            self._update_timer.start()

    def _commit_settings(self):
        if (self.selection._context() != self._roi_scope
                or self.selection.authoring_binding() != self._editor_binding):
            return False
        dialog = self.settings_dialog
        if dialog is not None:
            if self._mode == UI_MODE_PIPELINE_GRAPH:
                if not dialog.commit_settings(quiet=True):
                    self.status_label.setText(self.tr("Изменения не применены. Проверьте настройки шага."))
                    return False
            else:
                dialog._flush_numeric_preview()
        self.status_label.clear()
        return True

    def _run_preview(self):
        if self._closed or not self._commit_settings():
            return
        if active_scope(self.panel) is not None:
            return
        if (getattr(self.panel, "panel_role", None) is CVPanelRole.PRESENTATION_FULL_IMAGE
                or not auto_recalculate_result_enabled(self.panel)):
            self.panel.apply(force_save=False, show_warning_dialogs=False, automatic=True)

    def _calculate_explicitly(self):
        self._update_timer.stop()
        if self._commit_settings():
            self.panel.apply(force_save=False, show_warning_dialogs=False, explicit_run=True)

    def _toggle_fullscreen(self):
        self._changing_presentation = True
        if self.isFullScreen():
            self.showNormal()
        else:
            self.showFullScreen()
        self.retranslate_ui()
        QTimer.singleShot(0, self, self._finish_presentation_change)

    def _finish_presentation_change(self):
        self._changing_presentation = False

    def _close_when_inactive(self):
        if self._closed or self._changing_presentation or not self.isVisible():
            return
        active = QApplication.activePopupWidget() or QApplication.activeModalWidget() or QApplication.activeWindow()
        while active is not None:
            if active is self:
                return
            active = active.parentWidget()
        self.close()

    def event(self, event):
        if event.type() == QEvent.Type.WindowDeactivate and hasattr(self, "_closed"):
            QTimer.singleShot(0, self, self._close_when_inactive)
        return super().event(event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.close()
            event.accept()
            return
        if event.key() == Qt.Key.Key_F11:
            self._toggle_fullscreen()
            event.accept()
            return
        super().keyPressEvent(event)

    def closeEvent(self, event):
        if not self._closed:
            if self._update_timer.isActive():
                self._commit_settings()
            self._closed = True
            self._update_timer.stop()
            for signal, slot in self._connections:
                try:
                    signal.disconnect(slot)
                except (RuntimeError, TypeError):
                    pass
            self._connections.clear()
            self._restore_settings()
            if self._created_dialog and isValid(self.settings_dialog):
                self.settings_dialog.reject()
                self.settings_dialog.deleteLater()
        super().closeEvent(event)

    def retranslate_ui(self):
        self.title_label.setText(self.tr("Предпросмотр обработки"))
        self.setWindowTitle(self.title_label.text())
        self.fit_button.setText(self.tr("Вписать"))
        self.actual_button.setToolTip(self.tr("Исходный размер изображения"))
        self.calculate_button.setText(self.tr("Рассчитать"))
        self.calculate_button.setToolTip(self.tr("Рассчитать изображение с текущими параметрами"))
        name = dict(self.selection.stages()).get(self._stage_id)
        if name is None:
            name = self.panel.single_method_box.currentText()
        self.settings_title.setText(self.tr("Настройки: {method}").format(method=name))
        text = self.tr("Выйти из полноэкранного режима") if self.isFullScreen() else self.tr("Полноэкранный режим")
        self.fullscreen_button.setToolTip(text)
        self.fullscreen_button.setAccessibleName(text)
        self.fullscreen_button.setIcon(self.style().standardIcon(
            QStyle.StandardPixmap.SP_TitleBarNormalButton if self.isFullScreen() else QStyle.StandardPixmap.SP_TitleBarMaxButton))
        text = self.tr("Закрыть предпросмотр")
        self.close_button.setToolTip(text)
        self.close_button.setAccessibleName(text)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange and hasattr(self, "title_label"):
            self.retranslate_ui()
