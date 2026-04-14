from __future__ import annotations

from typing import Optional


def ask_pearai_bridge_consent() -> Optional[bool]:
    try:
        from PySide6.QtWidgets import QApplication, QMessageBox
    except Exception:
        return None
    app = QApplication.instance()
    owns_app = app is None
    if app is None:
        app = QApplication([])
    title = "Screph → PearAI"
    text = "Установить расширение Screph Bridge для PearAI?"
    details = "\n".join(
        [
            "Это расширение:",
            "• читает запросы из pearai_artifacts/requests",
            "• автоматически отправляет их в чат PearAI",
            "• не читает другие файлы проекта",
        ]
    )
    box = QMessageBox()
    box.setWindowTitle(title)
    box.setText(text)
    box.setInformativeText(details)
    allow = box.addButton("Разрешить", QMessageBox.ButtonRole.AcceptRole)
    deny = box.addButton("Отключить", QMessageBox.ButtonRole.RejectRole)
    box.setDefaultButton(allow)
    box.exec()
    if owns_app:
        app.quit()
    return box.clickedButton() == allow
