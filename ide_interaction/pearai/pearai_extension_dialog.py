from __future__ import annotations

from typing import Optional
from screph_process.messages import translate


def ask_pearai_bridge_consent() -> Optional[bool]:
    from threading import current_thread, main_thread
    if current_thread() is not main_thread():
        return None  # Explicit setup owns consent; workers cannot create Qt UI.
    try:
        from PySide6.QtWidgets import QApplication, QMessageBox
    except Exception:
        return None
    app = QApplication.instance()
    owns_app = app is None
    if app is None:
        app = QApplication([])
    title = "Screph → PearAI"
    text = translate("CodeIntegrationMessages", "Установить расширение Screph Bridge для PearAI?")
    details = "\n".join(
        [
            translate("CodeIntegrationMessages", "Это расширение:"),
            translate("CodeIntegrationMessages", "• читает запросы из pearai_artifacts/requests"),
            translate("CodeIntegrationMessages", "• автоматически отправляет их в чат PearAI"),
            translate("CodeIntegrationMessages", "• не читает другие файлы проекта"),
        ]
    )
    box = QMessageBox()
    box.setWindowTitle(title)
    box.setText(text)
    box.setInformativeText(details)
    allow = box.addButton(translate("CodeIntegrationMessages", "Разрешить"), QMessageBox.ButtonRole.AcceptRole)
    deny = box.addButton(translate("CodeIntegrationMessages", "Отключить"), QMessageBox.ButtonRole.RejectRole)
    box.setDefaultButton(allow)
    box.exec()
    if owns_app:
        app.quit()
    return box.clickedButton() == allow
