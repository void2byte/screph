"""Native source-manager folder import with scoped dialogs and owned cleanup."""
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import QApplication, QFileDialog, QDialogButtonBox
from shiboken6 import isValid

from application_test_lab.applied_cv_demo.capture_scope import OwnedPhotoCaptureScope
from application_test_lab.guided_tour.video_import import _ModalClick
from application_test_lab.ros_film.workflow_actions import NativeModalOwner
from screen_selector.capture.ui.media_source_picker import _MediaSourcePickerDialog


class FolderScope(OwnedPhotoCaptureScope):
    def claim(self, directory):
        directory = Path(directory).resolve(strict=True)
        specs = self.frames.get_timeline_media_source_specs()
        if (len(specs) != 1 or specs[0].kind != "image_folder"
                or Path(specs[0].path).resolve() != directory or self.widget.get_frame_count() != 3):
            raise AssertionError("Capture did not import the exact three-image folder")
        self._requested_path = directory
        self._owned_binding = self._binding()
        self._owned_source_settings = self._settings_binding()

    def close(self):
        if not self.closed and self._owned_binding is None and self._requested_path is not None:
            self._require_idle()
            specs = self.frames.get_timeline_media_source_specs()
            if specs:
                if (len(specs) != 1 or specs[0].kind != "image_folder"
                        or Path(specs[0].path).resolve() != self._requested_path):
                    raise RuntimeError("Refusing to release a different folder import")
                self._owned_binding = self._binding()
                self._owned_source_settings = self._settings_binding()
        super().close()


class FolderImport(QObject):
    def __init__(self, ex, actions, scope):
        super().__init__(ex)
        self.ex, self.actions, self.scope = ex, actions, scope
        self.t = NativeModalOwner(ex, actions)
        self.error, self.phase = "", ""
        self.dialog = self.folder = None
        self.clicks, self.dialogs = [], []
        ex.defer(self.close)

    def eventFilter(self, widget, event):
        if event.type() != QEvent.Type.Show:
            return False
        if self.phase == "sources" and isinstance(widget, _MediaSourcePickerDialog):
            if widget.parentWidget() is self.scope.capture.view.ui_manager.source_panel:
                self.dialog = widget
        elif self.phase == "folder" and isinstance(widget, QFileDialog) and widget.parentWidget() is self.dialog:
            self.folder = widget
        else:
            return False
        self.dialogs.append(widget)
        self.ex.context.dialog_guard.defer_dialog(widget, 180)
        stable_host = self.dialog if isinstance(widget, QFileDialog) else self.ex.selector
        widget.finished.connect(lambda _result, host=stable_host: self.ex.set_host(host),
                                Qt.ConnectionType.DirectConnection)
        return False

    def check(self):
        if self.error:
            raise RuntimeError(self.error)

    def fail(self, error):
        self.error = str(error)
        for dialog in reversed(self.dialogs):
            if isValid(dialog) and dialog.isVisible():
                dialog.reject()

    def click(self, widget):
        click = _ModalClick(self, widget)
        self.clicks.append(click)
        return click

    def run(self, directory):
        ex, ui = self.ex, self.scope.capture.view.ui_manager.source_panel
        self.scope._requested_path = Path(directory).resolve(strict=True)
        QApplication.instance().installEventFilter(self)
        # Qt's real directory picker makes the native choice visible and recordable.
        original = QApplication.testAttribute(Qt.ApplicationAttribute.AA_DontUseNativeDialogs)
        QApplication.setAttribute(Qt.ApplicationAttribute.AA_DontUseNativeDialogs, True)
        ex.defer(QApplication.setAttribute, Qt.ApplicationAttribute.AA_DontUseNativeDialogs, original)
        yield from self.actions.choose(ui.source_type_combo, "media_files")
        self.phase = "sources"
        self.click(ui.browse_btn)
        yield ex.wait(lambda: self.dialog is not None or bool(self.error), "Открыт менеджер источников Capture", 15)
        self.check()
        ex.set_host(self.dialog)
        self.phase = "folder"
        self.click(self.dialog.add_folder_btn)
        yield ex.wait(lambda: self.folder is not None or bool(self.error), "Открыт выбор папки фотографий", 15)
        self.check()
        ex.set_host(self.folder)
        self.folder.setDirectory(str(Path(directory).parent))
        self.folder.selectFile(str(directory))
        buttons = self.folder.findChild(QDialogButtonBox)
        accept = buttons.button(QDialogButtonBox.StandardButton.Open)
        if accept is None:
            accept = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.click(accept)
        yield ex.wait(lambda: not isValid(self.folder) or not self.folder.isVisible() or bool(self.error), "Папка фотографий выбрана", 15)
        self.check()
        ex.set_host(self.dialog)
        ok = self.dialog.button_box.button(QDialogButtonBox.StandardButton.Ok)
        yield ex.wait(lambda: ok.isEnabled() or bool(self.error), "Capture проверил содержимое папки", 40)
        self.check()
        self.click(ok)
        yield ex.wait(lambda: all(click.done for click in self.clicks) or bool(self.error), "Источник принят через панель Capture", 30)
        self.check()
        ex.set_host(ex.selector)
        yield ex.wait(lambda: self.scope.widget.get_frame_count() == 3
            and not self.scope.source.is_media_update_pending
            and not self.scope.source.has_active_media_import(), "Три фотографии готовы в таймлайне", 45)
        self.scope.claim(directory)
        QApplication.instance().removeEventFilter(self)

    def close(self):
        QApplication.instance().removeEventFilter(self)
        for click in self.clicks:
            click.stop()
        for dialog in reversed(self.dialogs):
            if isValid(dialog):
                if dialog.isVisible():
                    dialog.reject()
                self.ex.context.dialog_guard.release_dialog(dialog)
