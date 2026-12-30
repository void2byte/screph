from copy import deepcopy
import os
from pathlib import Path
from threading import Event, get_ident

from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QInputDialog, QWidget

from settings_modules.skills_browser_ports import skills_browser_ports
from ui_common.agent_skills_dialog import SkillsDialog


def test_worker_completion_channel_deleted_during_operation_is_safe(qtbot):
    from shiboken6 import delete, isValid
    from ui_common.agent_skills_view import _Job

    delivered = []

    def operation():
        delete(job.result)
        return {"skills": []}

    job = _Job(1, "catalog", operation, delivered.append)
    job.run()
    assert not isValid(job.result)
    assert not delivered


class SkillsService:
    def __init__(self):
        self.skills = [
            {"name": "alpha", "description": "Inspect documents", "path": "C:/skills/alpha/SKILL.md", "scope": "user", "enabled": True},
            {"name": "beta", "description": "Build websites", "path": "C:/skills/beta/SKILL.md", "scope": "project", "enabled": False},
        ]
        self.threads = []
        self.failure = False
        self.started = Event()
        self.release = None
        self.finished = Event()

    def list_skills(self, *, force_reload):
        assert force_reload
        self.threads.append(get_ident())
        self.started.set()
        if self.release:
            assert self.release.wait(5)
        self.finished.set()
        return {"skills": deepcopy(self.skills), "errors": [], "roots": ["C:/skills"], "can_create": True}

    def preview_skill(self, path):
        self.threads.append(get_ident())
        return "# Instructions\n" + path

    def set_enabled(self, path, enabled):
        self.threads.append(get_ident())
        if self.failure:
            raise OSError("permission denied")
        next(skill for skill in self.skills if skill["path"] == path)["enabled"] = enabled


def opened(qtbot, service):
    dialog = SkillsDialog(service, ports=skills_browser_ports())
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: dialog.refresh_button.isEnabled())
    qtbot.waitUntil(lambda: bool(dialog.preview.toPlainText()))
    return dialog


def test_catalog_preview_and_filter_are_asynchronous(qtbot):
    service = SkillsService()
    dialog = opened(qtbot, service)
    assert dialog.windowModality() == Qt.WindowModality.NonModal
    assert dialog.skills_list.count() == 2
    assert "alpha" in dialog.details.text()
    assert all(thread != get_ident() for thread in service.threads)
    qtbot.keyClicks(dialog.search, "websites")
    assert dialog.skills_list.count() == 1
    assert "beta" in dialog.details.text()
    qtbot.waitUntil(lambda: "beta" in dialog.preview.toPlainText())
    qtbot.keyClicks(dialog.search, "missing")
    assert dialog.skills_list.count() == 0
    assert not dialog.use_button.isEnabled()
    assert "По вашему запросу" in dialog.status.text()


def test_use_is_enabled_only_for_current_enabled_skill(qtbot):
    dialog = opened(qtbot, SkillsService())
    with qtbot.waitSignal(dialog.use_requested) as signal:
        qtbot.mouseClick(dialog.use_button, Qt.MouseButton.LeftButton)
    assert signal.args == [{"name": "alpha", "path": "C:/skills/alpha/SKILL.md"}]
    dialog.skills_list.setCurrentRow(1)
    assert not dialog.use_button.isEnabled()
    with qtbot.assertNotEmitted(dialog.use_requested):
        qtbot.mouseClick(dialog.use_button, Qt.MouseButton.LeftButton)


def test_toggle_refreshes_confirmed_state_and_preserves_selection(qtbot):
    service = SkillsService()
    dialog = opened(qtbot, service)
    dialog.skills_list.setCurrentRow(1)
    qtbot.mouseClick(dialog.toggle_button, Qt.MouseButton.LeftButton)
    assert not dialog.use_button.isEnabled()
    qtbot.waitUntil(lambda: dialog.use_button.isEnabled())
    assert service.skills[1]["enabled"] is True
    assert "beta" in dialog.details.text()
    assert dialog.toggle_button.text() == "Отключить"
    assert all(thread != get_ident() for thread in service.threads)


def test_failed_mutation_keeps_selection_and_disabled_state(qtbot):
    service = SkillsService()
    service.failure = True
    dialog = opened(qtbot, service)
    dialog.skills_list.setCurrentRow(1)
    qtbot.mouseClick(dialog.toggle_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: "permission denied" in dialog.status.text())
    assert dialog.toggle_button.isEnabled()
    assert dialog.toggle_button.text() == "Включить"
    assert not dialog.use_button.isEnabled()
    assert not service.skills[1]["enabled"]


def test_create_emits_specialization(qtbot, monkeypatch):
    dialog = opened(qtbot, SkillsService())
    monkeypatch.setattr(QInputDialog, "getText", lambda *args: ("  Review invoices  ", True))
    with qtbot.waitSignal(dialog.create_requested) as signal:
        qtbot.mouseClick(dialog.create_button, Qt.MouseButton.LeftButton)
    assert signal.args == ["Review invoices"]


def test_close_during_catalog_does_not_block_or_deliver_late_result(qtbot):
    service = SkillsService()
    service.release = Event()
    dialog = SkillsDialog(service, ports=skills_browser_ports())
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(service.started.is_set)
    assert not dialog.refresh_button.isEnabled()
    ticks = []
    dialog.close()
    QTimer.singleShot(0, lambda: ticks.append(True))
    qtbot.waitUntil(lambda: bool(ticks))
    assert dialog.skills_list.count() == 0
    service.release.set()
    qtbot.waitUntil(service.finished.is_set)
    # Drain queued events without relying on a fixed timing delay.
    QTimer.singleShot(0, lambda: ticks.append(True))
    qtbot.waitUntil(lambda: len(ticks) == 2)
    assert dialog.skills_list.count() == 0


def test_parent_destruction_cancels_inflight_job(qtbot):
    service = SkillsService()
    service.release = Event()
    parent = QWidget()
    dialog = SkillsDialog(service, parent, ports=skills_browser_ports())
    dialog.show()
    qtbot.waitUntil(service.started.is_set)
    destroyed = []
    dialog.destroyed.connect(lambda: destroyed.append(True))
    parent.deleteLater()
    qtbot.waitUntil(lambda: bool(destroyed))
    service.release.set()
    qtbot.waitUntil(service.finished.is_set)


def test_old_preview_cannot_replace_new_selection(qtbot):
    service = SkillsService()
    started, release, finished = Event(), Event(), Event()
    original = service.preview_skill

    def read(path):
        if "alpha" in path:
            started.set()
            assert release.wait(5)
            finished.set()
        return original(path)

    service.preview_skill = read
    dialog = SkillsDialog(service, ports=skills_browser_ports())
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(started.is_set)
    dialog.skills_list.setCurrentRow(1)
    qtbot.waitUntil(lambda: "beta" in dialog.preview.toPlainText())
    release.set()
    qtbot.waitUntil(finished.is_set)
    ticks = []
    QTimer.singleShot(0, lambda: ticks.append(True))
    qtbot.waitUntil(lambda: bool(ticks))
    assert "beta" in dialog.preview.toPlainText()
    assert "alpha" not in dialog.preview.toPlainText()


def test_open_folder_uses_current_catalog_path(qtbot, monkeypatch):
    dialog = opened(qtbot, SkillsService())
    opened_urls = []
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: opened_urls.append(url.toLocalFile()))
    dialog.skills_list.setCurrentRow(1)
    qtbot.mouseClick(dialog.open_button, Qt.MouseButton.LeftButton)
    assert opened_urls == ["C:/skills/beta"]


def test_russian_presentation_fits_component_and_retranslates(qtbot):
    service = SkillsService()
    service.skills[0].update(name="screph-pyside-ui", description="Разработка интерфейсов PySide6 и проверка жизненного цикла виджетов.")
    service.skills[1].update(name="screph-documentation", description="Актуализация документации и пользовательской справки.", scope="repo")
    service.preview_skill = lambda path: "# Интерфейсы Screph\n\nИспользуйте PySide6 и существующие сервисные границы.\n\n## Проверка\n\nПроверьте состояние, сигналы и закрытие окна."
    dialog = opened(qtbot, service)
    dialog.resize(720, 520)
    dialog.retranslate_ui()
    qtbot.waitUntil(lambda: bool(dialog.preview.toPlainText()))
    assert dialog.windowTitle() == "Навыки"
    assert dialog.search.accessibleName() == "Поиск навыков"
    assert "Область навыка: Пользователь" in dialog.details.text()
    assert "выбранном профиле Codex" in dialog.profile_note.text()
    assert "История текущего диалога сохраняется" in dialog.profile_note.text()
    assert dialog.minimumSizeHint().width() <= 720
    assert dialog.minimumSizeHint().height() <= 520
    output = os.environ.get("SCREPH_SKILLS_UI_PREVIEW")
    if output:
        target = Path(output)
        target.parent.mkdir(parents=True, exist_ok=True)
        assert dialog.grab().save(str(target))
