from __future__ import annotations

from typing import Optional
from screph_process.messages import translate


def ask_codex_vscode_bridge_consent() -> Optional[bool]:
    from threading import current_thread, main_thread
    if current_thread() is not main_thread():
        # Background handoffs require consent saved by the explicit setup UI.
        # They must neither create Qt widgets nor infer an installation choice.
        return None
    try:
        from PySide6.QtWidgets import QApplication, QMessageBox
    except Exception:
        return None
    app = QApplication.instance()
    owns_app = app is None
    if app is None:
        app = QApplication([])
    title = "Screph -> Codex VS Code"
    text = translate(
        "CodeIntegrationMessages",
        "Установить расширение Screph Bridge для Codex в VS Code?",
    )
    details = "\n".join(
        [
            translate("CodeIntegrationMessages", "Это расширение:"),
            translate("CodeIntegrationMessages", "- читает запросы из codex_artifacts/requests"),
            translate("CodeIntegrationMessages", "- автоматически открывает чат Codex в VS Code"),
            translate("CodeIntegrationMessages", "- прикрепляет guide и project_json к треду Codex"),
        ]
    )
    box = QMessageBox()
    box.setWindowTitle(title)
    box.setText(text)
    box.setInformativeText(details)
    allow = box.addButton(translate("CodeIntegrationMessages", "Разрешить"), QMessageBox.ButtonRole.AcceptRole)
    box.addButton(translate("CodeIntegrationMessages", "Не устанавливать"), QMessageBox.ButtonRole.RejectRole)
    box.setDefaultButton(allow)
    box.exec()
    if owns_app:
        app.quit()
    return box.clickedButton() == allow
