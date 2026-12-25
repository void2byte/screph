from __future__ import annotations

from ui_common import notifications

import logging
import os
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from PySide6.QtWidgets import QFileDialog, QWidget
from PySide6.QtCore import QObject, QT_TRANSLATE_NOOP, Signal, Slot

from ..editor_documents import (
    DocumentSnapshot,
    DocumentStore,
    EditorDocumentController,
    read_editor_file,
)
from ..editor_host import EditorHost, create_editor_host, inspect_editor_host_selection
from .editor_document_workflow import EditorDocumentWorkflow


logger = logging.getLogger(__name__)
UNTITLED_TAB_TITLE = QT_TRANSLATE_NOOP("CodegenWidget", "Без имени {number}")


class CodegenEditorSessionController(QObject):
    """Owns the Qt-facing lifecycle of the single Monaco document session."""

    busy_changed = Signal(bool)

    def __init__(
        self,
        *,
        parent: QWidget,
        editor: object,
        document_tabs: object,
        document_store: DocumentStore,
        default_projects_dir: Path,
        translate: Callable[[str], str],
        on_active_document: Callable[[DocumentSnapshot], None],
        set_status: Callable[..., None],
        select_explorer_path: Callable[[Path], None],
    ) -> None:
        super().__init__(parent)
        self.parent = parent
        self.editor = editor
        self.document_tabs = document_tabs
        self.document_store = document_store
        self.default_projects_dir = Path(default_projects_dir)
        self.translate = translate
        self.on_active_document = on_active_document
        self.set_status = set_status
        self.select_explorer_path = select_explorer_path
        self._refreshing_tabs = False

        diagnostics = inspect_editor_host_selection(editor=editor)
        self.host = create_editor_host(
            editor=editor,
            document_store=document_store,
            workspace_root=default_projects_dir,
        )
        self.documents = EditorDocumentController(
            host=self.host,
            store=document_store,
        )
        self.workflow = EditorDocumentWorkflow(self)
        from ..editor_documents.agent_port import MonacoDocumentPort
        self.agent_documents = MonacoDocumentPort(self)
        self.workflow.busy_changed.connect(self.busy_changed)
        self._bind_host_events()
        from .explorer.file_operations import file_operation_dispatcher
        file_operation_dispatcher().changed.connect(self._on_file_operation)
        logger.info(
            "codegen.editor_host.selected host=%s requested=%s monaco_ready=%s "
            "widget_supported=%s reasons=%s",
            diagnostics.selected_host,
            diagnostics.requested,
            diagnostics.monaco_ready,
            diagnostics.widget_supported,
            ",".join(diagnostics.reasons),
        )

    def initialize(self) -> DocumentSnapshot:
        snapshot = self.host.initialize()
        self._publish_active(snapshot)
        self.refresh_tabs()
        return snapshot

    @Slot(object)
    def _on_file_operation(self, result) -> None:
        self.host.reconcile_file_operation(result.plan.source, result.plan.destination)
        snapshot = self.active_snapshot()
        if snapshot is not None:
            self._publish_active(snapshot)
        self.refresh_tabs()

    def set_workspace_root(self, workspace_root: Path) -> None:
        setter = getattr(self.host, "set_workspace_root", None)
        if callable(setter):
            setter(Path(workspace_root))

    def close_language_services(self, *, done: Callable[[], None] | None = None) -> None:
        closer = getattr(self.host, "close_language_services", None)
        if callable(closer):
            closer(done=done)
        elif done is not None:
            done()

    def active_text(self) -> str:
        return self.host.current_text()

    def active_snapshot(self) -> DocumentSnapshot | None:
        return self.host.snapshot()

    def active_file_path(self) -> Path | None:
        return self.host.current_file_path()

    def capture_selection(self) -> str:
        return self.host.capture_selection()

    def set_text(
        self,
        text: str,
        *,
        file_path: Path | None = None,
        clean: bool = True,
    ) -> DocumentSnapshot:
        snapshot = self.documents.show_text(
            str(text or ""),
            file_path=file_path,
            clean=clean,
        )
        self._publish_active(snapshot)
        self.refresh_tabs()
        return snapshot

    def is_bound_to_path(self, file_path: Path | None) -> bool:
        return bool(file_path is not None and self.host.is_bound_to_path(file_path))

    def open_file_dialog(self) -> None:
        active = self.active_file_path()
        initial_dir = (
            os.fspath(active.parent)
            if active is not None
            else os.fspath(self.default_projects_dir)
        )
        file_path, _ = QFileDialog.getOpenFileName(
            self.parent,
            self.translate("Открыть файл"),
            initial_dir,
            self.translate(
                "Кодовые файлы (*.py);;Python файлы (*.py);;Все файлы (*.*)"
            ),
        )
        if file_path:
            self.open_path(Path(file_path))

    def open_path(self, file_path: Path) -> DocumentSnapshot | None:
        try:
            target = Path(file_path)
            if target.is_dir():
                return None
            snapshot = self.documents.open_path(target)
        except Exception as exc:
            self._show_error(
                self.translate("Не удалось открыть файл:\n{error}").format(
                    error=exc
                )
            )
            return None
        self._publish_active(snapshot)
        self.refresh_tabs()
        self.select_explorer_path(target)
        return snapshot

    @property
    def document_operation_busy(self) -> bool:
        return self.workflow.busy

    def save(self, *, done=None) -> None:
        snapshot = self.active_snapshot()
        if snapshot is not None:
            self.workflow.start([snapshot.document_id], mode="save", done=done)
        elif done is not None:
            done(False)

    def save_as(self, *, done=None) -> None:
        snapshot = self.active_snapshot()
        if snapshot is not None:
            self.workflow.start([snapshot.document_id], mode="save_as", done=done)
        elif done is not None:
            done(False)

    def reload_active(self) -> None:
        snapshot = self.active_snapshot()
        if snapshot is not None:
            self.workflow.start([snapshot.document_id], mode="reload")

    def prepare_run(self, file_path: Path, done) -> None:
        snapshot = self.document_store.find_by_file_path(file_path)
        if snapshot is None:
            done(file_path.is_file())
        else:
            self.workflow.start([snapshot.document_id], mode="save", target=file_path, done=done)

    def cancel_pending(self) -> None:
        self.workflow.cancel()

    def request_close(self, done) -> None:
        ids = [snapshot.document_id for snapshot in self.document_store.snapshots()]
        if ids:
            self.workflow.start(ids, mode="close_all", done=done)
        else:
            done(True)

    def on_tab_changed(self, index: int) -> None:
        if self._refreshing_tabs or index < 0:
            return
        document_id = str(self.document_tabs.tabData(index) or "").strip()
        if not document_id:
            return
        try:
            snapshot = self.documents.activate(document_id)
        except Exception:
            logger.exception("Failed to activate Monaco document %s", document_id)
            return
        self._publish_active(snapshot)
        self.refresh_tabs()

    def on_tab_close_requested(self, index: int) -> None:
        if index < 0:
            return
        document_id = str(self.document_tabs.tabData(index) or "").strip()
        if self.document_store.document_snapshot(document_id) is None:
            return
        def closed(success):
            if success and self.active_snapshot() is None:
                self.initialize()
        self.workflow.start([document_id], mode="close", done=closed)

    def refresh_tabs(self) -> None:
        snapshots = self.document_store.snapshots()
        active_id = self.document_store.active_document_id
        self._refreshing_tabs = True
        try:
            self.document_tabs.blockSignals(True)
            while self.document_tabs.count():
                self.document_tabs.removeTab(self.document_tabs.count() - 1)
            active_index = -1
            for index, snapshot in enumerate(snapshots):
                self.document_tabs.addTab(self._tab_title(snapshot, index=index))
                self.document_tabs.setTabData(index, snapshot.document_id)
                self.document_tabs.setTabToolTip(
                    index,
                    snapshot.file_path or snapshot.document_id,
                )
                if snapshot.document_id == active_id:
                    active_index = index
            if active_index >= 0:
                self.document_tabs.setCurrentIndex(active_index)
        finally:
            self.document_tabs.blockSignals(False)
            self._refreshing_tabs = False

    def show_diff(
        self,
        *,
        original_text: str,
        modified_text: str,
        file_path: Path | None = None,
        title: str = "",
    ) -> None:
        self.documents.show_diff(
            original_text=original_text,
            modified_text=modified_text,
            file_path=file_path,
            title=title,
        )

    def set_diagnostics(
        self,
        *,
        document_id: str,
        diagnostics: Sequence[Mapping[str, Any]],
    ) -> DocumentSnapshot:
        return self.host.set_diagnostics(document_id, diagnostics)

    def _bind_host_events(self) -> None:
        qt_bridge = getattr(self.host, "qt_bridge", None)
        if qt_bridge is None:
            return
        try:
            qt_bridge.event_received.connect(self._on_host_event)
            qt_bridge.event_error.connect(self._on_host_error)
        except Exception:
            logger.exception("Failed to connect Monaco editor host events")

    def _on_host_event(self, event) -> None:
        snapshot = self.document_store.snapshot()
        if snapshot is None:
            return
        self._publish_active(snapshot)
        if str(getattr(event, "kind", "") or "") == "documentChanged":
            changed = self.document_store.document_snapshot(event.payload.get("documentId", ""))
            if changed is not None:
                self._update_tab(changed)
        else:
            self.refresh_tabs()

    def _on_host_error(self, message: str) -> None:
        error_text = str(message or "Monaco bridge error")
        logger.error("Codegen Monaco bridge rejected an event: %s", error_text)
        self.set_status(
            self.translate("Ошибка Monaco: {error}").format(error=error_text),
            color="red",
        )

    def _publish_active(self, snapshot: DocumentSnapshot) -> None:
        self.on_active_document(snapshot)

    def _update_tab(self, snapshot: DocumentSnapshot) -> None:
        for index in range(self.document_tabs.count()):
            if str(self.document_tabs.tabData(index) or "") == snapshot.document_id:
                self.document_tabs.setTabText(
                    index,
                    self._tab_title(snapshot, index=index),
                )
                return

    def _tab_title(self, snapshot: DocumentSnapshot, *, index: int) -> str:
        title = (
            Path(snapshot.file_path).name
            if snapshot.file_path
            else self.translate(UNTITLED_TAB_TITLE).format(number=index + 1)
        )
        return f"{title} *" if snapshot.dirty else title

    def _show_error(self, message: str) -> None:
        notifications.warning(
            self.parent,
            self.translate("Ошибка"),
            message,
        )


__all__ = ["CodegenEditorSessionController"]
