from __future__ import annotations

from typing import Optional


def ask_codex_vscode_bridge_consent() -> Optional[bool]:
    try:
        from PySide6.QtWidgets import QApplication, QMessageBox
    except Exception:
        return None
    app = QApplication.instance()
    owns_app = app is None
    if app is None:
        app = QApplication([])
    title = "Screph -> Codex VS Code"
    text = "Установить расширение Screph Bridge для Codex в VS Code?"
    details = "\n".join(
        [
            "Это расширение:",
            "- читает запросы из codex_artifacts/requests",
            "- автоматически открывает чат Codex в VS Code",
            "- прикрепляет guide и project_json к треду Codex",
        ]
    )
    box = QMessageBox()
    box.setWindowTitle(title)
    box.setText(text)
    box.setInformativeText(details)
    allow = box.addButton("Разрешить", QMessageBox.ButtonRole.AcceptRole)
    box.addButton("Отключить", QMessageBox.ButtonRole.RejectRole)
    box.setDefaultButton(allow)
    box.exec()
    if owns_app:
        app.quit()
    return box.clickedButton() == allow
