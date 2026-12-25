"""Small Selector bridge to the standalone Windows UI recording inspector."""
from __future__ import annotations

import json

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QDialog

from automation_runtime.windows_ui.inspector import RecordingUiInspector
from ide_interaction.agent_handoff_v2.capture_resources import CAPTURE_CONTEXT_ROLE
from . import code_tool_service


def open_recording_inspection(handler, resources, *, canonical, workspace,
                              current, validate_dispatch) -> None:
    context_resource = next(resource for resource in resources if resource.semantic_role == CAPTURE_CONTEXT_ROLE)
    dialog = RecordingUiInspector(json.loads(context_resource.data),
                                  parent=handler.main_window_ref, current=current)
    handler._recording_ui_inspector = dialog

    def done(result):
        handler._recording_codegen_pending = False
        handler._recording_ui_inspector = None
        try:
            if result != QDialog.DialogCode.Accepted:
                return
            if not validate_dispatch():
                code_tool_service._publish_dispatch_result(handler, code_tool_service.CodeToolDispatchResult(
                    status="failed", code="recording_context_changed",
                    message=QCoreApplication.translate("RecordingCodegenService",
                        "Контекст проекта изменился. Повторите команду «Код по записи»."),
                ))
                return
            code_tool_service.send_code_context(
                handler, str(canonical.parent), str(canonical),
                workspace_dir=str(workspace), explicit_request=True,
                delivery_resources=tuple(resources),
                objective=QCoreApplication.translate("RecordingCodegenService",
                    "Создай или обнови программу по действиям выбранной записи и сохранённому проекту. "
                    "Используй recorded_automation_context и windows_ui_runtime_guide для порядка действий "
                    "и поиска Windows UI. Кандидаты windows_ui_analysis не подтверждают совпадение цели. "
                    "Повторно проверяй цели, соблюдай выбранный пользователем способ ввода. "
                    "Укажи недостающие данные и реально выполненные проверки."),
            )
        finally:
            dialog.deleteLater()

    dialog.finished.connect(done)
    dialog.open()
