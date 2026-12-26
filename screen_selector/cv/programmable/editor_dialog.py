"""Manual source editing through the existing Screph Code Monaco surface."""

from __future__ import annotations

from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QVBoxLayout, QWidget


class CodeMethodEditorDialog(QDialog):
    """A narrow dialog around the existing mandatory editor factory."""

    def __init__(self, source: str, parent: QWidget | None = None, *, editor_factory=None,
                 commit_source=None, commit_revision=None) -> None:
        super().__init__(parent)
        self._source = str(source or "")
        self._accepted_source: str | None = None
        self._host = None
        self._editor_closed = False
        self._document_owner = None
        self._accept_operation = None
        self.setObjectName("cvCodeMethodEditorDialog")
        self.setWindowTitle(self.tr("Код Python"))
        self.resize(760, 520)
        layout = QVBoxLayout(self)
        self._message = QLabel(self)
        self._message.setWordWrap(True)
        layout.addWidget(self._message)
        host = None
        try:
            if editor_factory is None:
                from ide_interaction.codegen.gui.ui_generation_tab import create_primary_code_editor
                editor_factory = create_primary_code_editor
            from ide_interaction.codegen.gui.ui_generation_tab import editor_widget_for_layout
            from ide_interaction.codegen.editor_documents import DocumentStore
            from ide_interaction.codegen.editor_host import create_editor_host
            self._editor = editor_factory(self)
            self._editor_widget = editor_widget_for_layout(self._editor)
            if not isinstance(self._editor_widget, QWidget):
                raise TypeError("Screph Code editor did not expose a QWidget surface")
            self._store = DocumentStore()
            self._store.open_document(self._source, clean=True)
            host = create_editor_host(editor=self._editor, document_store=self._store)
            host.initialize()
            self._host = host
            from .editor_document_port import CodeSourceDocumentOwner
            self._document_owner = CodeSourceDocumentOwner(
                self, commit_source=commit_source, commit_revision=commit_revision)
            self._document_owner.port.finished.connect(self._accept_finished)
            layout.addWidget(self._editor_widget, 1)
            self._message.setText(self.tr(
                "Функция process(inputs) получает и возвращает словари. Порты можно задать перед функцией, например\n"
                "INPUTS = {'left': 'image', 'right': 'image', 'roi': 'mask?'}\n"
                "OUTPUTS = {'light': 'mask', 'dark': 'mask'}\n"
                "Знак ? обозначает необязательный вход. Для списка используйте 'image+' или 'image*' "
                "(необязательный список). Сохраните код, чтобы обновить порты."
            ))
        except Exception as exc:
            self._editor = None
            self._editor_widget = None
            closer = getattr(host, "close_language_services", None)
            if callable(closer):
                closer()
            self._host = None
            self._message.setText(self.tr("Редактор Screph Code недоступен: {error}").format(error=exc))
        self._buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, self)
        self._buttons.accepted.connect(self.accept)
        self._buttons.rejected.connect(self.reject)
        self._buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(self._host is not None)
        layout.addWidget(self._buttons)

    def source(self) -> str:
        if self._accepted_source is not None:
            return self._accepted_source
        return self._host.current_text() if self._host is not None else self._source

    def closeEvent(self, event) -> None:
        self._shutdown_editor()
        super().closeEvent(event)

    def accept(self) -> None:
        if self._document_owner is None or self._accept_operation is not None:
            return
        port = self._document_owner.port
        try:
            row = port.documents()[0]
            result = port.execute("save" if row["can_save"] else "read", row["document_id"])
            self._accept_operation = result["operation_ref"]
            self._buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(False)
        except (ValueError, RuntimeError, IndexError):
            self._message.setText(self.tr("Не удалось получить актуальный код из редактора. Повторите сохранение."))

    def _accept_finished(self, token, result) -> None:
        if token != self._accept_operation:
            return
        self._accept_operation = None
        self._buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(True)
        if result.get("state") != "completed":
            self._message.setText(
                self.tr("Код сохранён, но редактор не подтвердил обновление. Повторите проверку.")
                if result.get("mutation_applied") is True else
                self.tr("Код не сохранён: редактор или настройки операции изменились."))
            return
        self._accepted_source = (self._document_owner.committed_source
                                 if result.get("operation") == "save" else result["text"])
        self.done(int(QDialog.DialogCode.Accepted))

    def done(self, result: int) -> None:
        if result == int(QDialog.DialogCode.Accepted) and self._accepted_source is None:
            self.accept()
            return
        self._shutdown_editor()
        super().done(result)

    def _shutdown_editor(self) -> None:
        if self._editor_closed:
            return
        self._editor_closed = True
        if self._document_owner is not None:
            self._document_owner.close()
        closer = getattr(self._host, "close_language_services", None)
        if callable(closer):
            closer()
