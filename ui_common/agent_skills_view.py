"""Shared, asynchronous skills browser for native agent chats."""
from __future__ import annotations

from functools import partial
from contextlib import AbstractContextManager
from contextvars import copy_context
from dataclasses import dataclass
from pathlib import Path
from threading import Event
from typing import Callable

from PySide6.QtCore import QEvent, QRunnable, QThreadPool, Qt, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QHBoxLayout, QInputDialog, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QListView, QPlainTextEdit, QPushButton, QSplitter, QVBoxLayout, QWidget,
)

from .worker_result import WorkerResult


class _Job(QRunnable):
    def __init__(self, generation: int, kind: str, operation: Callable, deliver: Callable):
        super().__init__()
        self.generation = generation
        self.kind = kind
        self.operation = operation
        self.result = WorkerResult(deliver)
        self.cancelled = Event()

    def run(self):
        value, error = None, ""
        if not self.cancelled.is_set():
            try:
                value = self.operation()
            except Exception as exc:
                error = str(exc) or type(exc).__name__
        # A cancelled job delivers too: its carrier is released by delivery, and
        # the browser drops a result whose job it no longer keeps.
        self.result.deliver(self.generation, self.kind, value, error)


def _update_catalog(service, path: str, enabled: bool):
    service.set_enabled(path, enabled)
    return service.list_skills(force_reload=True)


@dataclass(frozen=True, slots=True)
class SkillsBrowserPorts:
    """Subject parts supplied by the composition; this package owns none of them."""

    mode_label: Callable[[str], str]
    # Attributes a write made inside the scope to one user action with this label.
    change_scope: Callable[[str], AbstractContextManager]


class SkillsBrowser(QWidget):
    """The service owns catalog paths and persistence; this widget owns presentation.

    Closing invalidates jobs without waiting for filesystem I/O.
    Jobs never retain the dialog; the application owns their results.
    """

    use_requested = Signal(object)
    create_requested = Signal(str)
    close_requested = Signal()
    selection_changed = Signal(object)
    catalog_changed = Signal()
    preview_changed = Signal()

    def __init__(self, service, parent=None, *, ports: SkillsBrowserPorts):
        super().__init__(parent)
        self.setObjectName("agentSkillsBrowser")
        self._service = service
        self._ports = ports
        self._jobs: dict[str, _Job] = {}
        self._generation = 0
        self._closed = False
        self._busy = False
        self._skills: list[dict] = []
        self._errors: list[str] = []
        self._can_create = False
        self._error = ""
        self._selected_path = ""
        self._preview_loading = False

        self.search = QLineEdit(self)
        self.search.setObjectName("agentSkillsSearch")
        self.search.setClearButtonEnabled(True)
        self.refresh_button = self._button("agentSkillsRefresh")
        self.create_button = self._button("agentSkillsCreate")
        top = QHBoxLayout()
        top.addWidget(self.search, 1)
        top.addWidget(self.refresh_button)
        top.addWidget(self.create_button)
        self.skills_list = QListWidget(self)
        self.skills_list.setObjectName("agentSkillsList")
        self.skills_list.setWordWrap(True)
        self.skills_list.setResizeMode(QListView.ResizeMode.Adjust)
        self.details = QLabel(self)
        self.details.setObjectName("agentSkillsDetails")
        self.details.setTextFormat(Qt.TextFormat.PlainText)
        self.details.setWordWrap(True)
        self.details.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.preview = QPlainTextEdit(self)
        self.preview.setObjectName("agentSkillsPreview")
        self.preview.setReadOnly(True)
        detail_widget = QWidget(self)
        detail_layout = self.detail_layout = QVBoxLayout(detail_widget)
        detail_layout.setContentsMargins(0, 0, 0, 0)
        detail_layout.addWidget(self.details)
        detail_layout.addWidget(self.preview, 1)
        splitter = QSplitter(self)
        splitter.addWidget(self.skills_list)
        splitter.addWidget(detail_widget)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 2)
        self.status = QLabel(self)
        self.status.setObjectName("agentSkillsStatus")
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        self.profile_note = QLabel(self)
        self.profile_note.setObjectName("agentSkillsProfileNote")
        self.profile_note.setWordWrap(True)
        self.toggle_button = self._button("agentSkillsToggle")
        self.open_button = self._button("agentSkillsOpenFolder")
        self.use_button = self._button("agentSkillsUse")
        self.close_button = self._button("agentSkillsClose")
        actions = QHBoxLayout()
        for button in (self.toggle_button, self.open_button):
            actions.addWidget(button)
        actions.addStretch(1)
        actions.addWidget(self.use_button)
        actions.addWidget(self.close_button)
        layout = QVBoxLayout(self)
        layout.addLayout(top)
        layout.addWidget(self.profile_note)
        layout.addWidget(splitter, 1)
        layout.addWidget(self.status)
        layout.addLayout(actions)
        self.search.textChanged.connect(self._filter)
        self.skills_list.currentItemChanged.connect(self._selection_changed)
        self.refresh_button.clicked.connect(self.refresh)
        self.toggle_button.clicked.connect(self._toggle)
        self.open_button.clicked.connect(self._open_folder)
        self.use_button.clicked.connect(self._use)
        self.create_button.clicked.connect(self._create)
        self.close_button.clicked.connect(self.close_requested)
        self.retranslate_ui()
        # The settings page is built with every chat. Discover native skills only when it is opened.
        self._load_on_show = True

    def showEvent(self, event):
        super().showEvent(event)
        if self._load_on_show:
            self.refresh()

    def _button(self, name):
        button = QPushButton(self)
        button.setObjectName(name)
        button.setAutoDefault(False)
        return button

    def _cancel(self, kind):
        job = self._jobs.pop(kind, None)
        if job is not None:
            job.cancelled.set()
            self.destroyed.disconnect(job.cancelled.set)

    def _start(self, kind, operation):
        self._cancel(kind)
        self._generation += 1
        job = _Job(self._generation, kind, operation, self._job_finished)
        self._jobs[kind] = job
        # Destruction without close (e.g. parent teardown) must cancel work too.
        self.destroyed.connect(job.cancelled.set)
        QThreadPool.globalInstance().start(job)

    @Slot()
    def refresh(self):
        if self._closed or self._busy:
            return
        self._load_on_show = False
        self._busy = True
        self._error = ""
        self._cancel("preview")
        self._start("catalog", partial(self._service.list_skills, force_reload=True))
        self._update_state()

    @Slot(object)
    def _job_finished(self, values):
        generation, kind, value, error = values
        job = self._jobs.get(kind)
        if self._closed or job is None or generation != job.generation:
            return
        self._jobs.pop(kind)
        self.destroyed.disconnect(job.cancelled.set)
        if kind == "preview":
            self._preview_loading = False
            self.preview.setPlainText(error or str(value or ""))
        else:
            self._busy = False
            self._error = error
            if not error:
                self._skills = list(value.get("skills", []))
                self._errors = list(value.get("errors", []))
                self._can_create = bool(value.get("can_create", False))
                self._task_profile = {key: value.get(key, "") for key in ("task_kind", "task_profile_policy")}
                self._filter()
                self.catalog_changed.emit()
                self._refresh_profile_note()
        self._update_state()
        if kind == "preview":
            # Observers receive the widget-applied document, not a worker signal.
            self.preview_changed.emit()

    def _current(self):
        item = self.skills_list.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    @staticmethod
    def display_name(skill):
        return skill.get("interface", {}).get("displayName") or skill["name"]

    def _filter(self, *_):
        selected = self._selected_path
        query = self.search.text().casefold().strip()
        self.skills_list.blockSignals(True)
        self.skills_list.clear()
        for skill in self._skills:
            if query and query not in (self.display_name(skill) + " " + skill["name"] + " " + skill.get("description", "")).casefold():
                continue
            state = self.tr("Включён") if skill.get("enabled", True) else self.tr("Отключён")
            item = QListWidgetItem(self.tr("%1 (%2)").replace("%1", self.display_name(skill)).replace("%2", state))
            item.setData(Qt.ItemDataRole.UserRole, skill)
            item.setToolTip("\n".join(filter(None, (self.display_name(skill), skill["name"], skill.get("description", ""), skill["path"]))))
            self.skills_list.addItem(item)
            if skill["path"] == selected:
                self.skills_list.setCurrentItem(item)
        if self.skills_list.currentItem() is None and self.skills_list.count():
            self.skills_list.setCurrentRow(0)
        self.skills_list.blockSignals(False)
        self._selection_changed()

    def _selection_changed(self, *_):
        self._cancel("preview")
        skill = self._current()
        self._selected_path = skill["path"] if skill else ""
        self._preview_loading = bool(skill)
        self.preview.clear()
        if skill and not self._closed:
            self._start("preview", partial(self._service.preview_skill, skill["path"]))
        self._update_state()
        self.selection_changed.emit(skill)

    def _update_state(self):
        skill = self._current()
        ready = bool(skill) and not self._busy and not self._closed
        self.refresh_button.setEnabled(not self._busy)
        self.search.setEnabled(not self._busy)
        self.skills_list.setEnabled(not self._busy)
        self.toggle_button.setEnabled(ready and bool(skill.get("can_toggle_enabled", skill.get("source") == "builtin" or skill.get("native_toggle_supported", True))))
        self.open_button.setEnabled(ready)
        self.use_button.setEnabled(ready and bool(skill.get("enabled", True)))
        self.create_button.setEnabled(self._can_create and not self._busy)
        self.toggle_button.setText(self.tr("Отключить") if skill and skill.get("source_enabled", skill.get("enabled", True)) else self.tr("Включить"))
        if skill and "source_enabled" in skill:
            if skill.get("source") == "builtin":
                self.toggle_button.setText(self.tr("Отключить в Screph") if self._service.get_rule(skill["id"]).get("enabled", True) else self.tr("Разрешить в Screph"))
            else:
                self.toggle_button.setText(self.tr("Отключить в профиле Codex") if skill.get("source_enabled") else self.tr("Включить в профиле Codex"))
        self.toggle_button.setAccessibleName(self.toggle_button.text())
        self.toggle_button.setToolTip(self.tr("Доступность в Screph также зависит от источников и индивидуального правила."))
        if skill:
            scopes = {
                "builtin": self.tr("Встроенный"),
                "user": self.tr("Пользователь"),
                "repo": self.tr("Проект"),
                "project": self.tr("Проект"),
                "system": self.tr("Система"),
                "admin": self.tr("Администратор"),
            }
            scope = skill.get("source", skill.get("scope", ""))
            scope_label = self.tr("Область навыка: %1").replace("%1", scopes.get(scope, scope)) if scope else ""
            self.details.setToolTip("\n".join((skill["name"], skill["path"])))
            self.details.setText("\n".join(filter(None, (self.display_name(skill), skill["name"] if self.display_name(skill) != skill["name"] else "", skill.get("description", ""), scope_label, self.access_reason_text(skill), self.classification_text(skill)))))
        else:
            self.details.setText(self.tr("Выберите навык, чтобы увидеть его инструкции."))
        self.preview.setPlaceholderText(self.tr("Загрузка инструкций…") if self._preview_loading else self.tr("Инструкции навыка"))
        if self._busy:
            message = self.tr("Загрузка навыков…")
        elif self._error:
            message = self.tr("Не удалось обновить навыки: %1").replace("%1", self._error)
        elif self._errors:
            message = "\n".join(str(error) for error in self._errors)
        elif not self._skills:
            message = self.tr("Навыки не найдены. Добавьте навык в папку навыков агента и обновите список.")
        elif not self.skills_list.count():
            message = self.tr("По вашему запросу навыки не найдены.")
        else:
            message = self.tr("Навыков: %1").replace("%1", str(self.skills_list.count()))
        self.status.setText(message)

    def _toggle(self):
        skill = self._current()
        if not skill or self._busy:
            return
        if skill.get("source") == "builtin":
            try:
                rule = self._service.get_rule(skill["id"])
                with self._ports.change_scope(self.tr("Включение навыка")):
                    self._service.set_rule(skill["id"], {**rule, "enabled": not rule.get("enabled", True)})
            except Exception as exc:
                self._error = str(exc)
                self._update_state()
                return
            self.refresh()
            return
        self._busy = True
        self._error = ""
        with self._ports.change_scope(self.tr("Включение навыка")):
            context = copy_context()
        self._start("catalog", partial(context.run, _update_catalog, self._service, skill["path"], not skill.get("source_enabled", skill.get("enabled", True))))
        self._update_state()

    def _open_folder(self):
        skill = self._current()
        if skill and not self._busy:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(skill["path"]).parent)))

    def _use(self):
        skill = self._current()
        if skill and skill.get("enabled", True) and not self._busy:
            self.use_requested.emit({"name": skill["name"], "path": skill["path"]})

    def _create(self):
        if not self._can_create or self._busy:
            return
        text, accepted = QInputDialog.getText(self, self.tr("Создать навык"), self.tr("На чём должен специализироваться новый навык?"))
        if accepted and text.strip():
            self.create_requested.emit(text.strip())

    def retranslate_ui(self):
        self._refresh_profile_note()
        self.search.setPlaceholderText(self.tr("Поиск навыков"))
        self.search.setAccessibleName(self.tr("Поиск навыков"))
        self.skills_list.setAccessibleName(self.tr("Доступные навыки"))
        self.preview.setAccessibleName(self.tr("Инструкции навыка"))
        for button, label in (
            (self.refresh_button, self.tr("Обновить")),
            (self.create_button, self.tr("Создать навык")),
            (self.open_button, self.tr("Открыть папку")),
            (self.use_button, self.tr("Использовать в чате")),
            (self.close_button, self.tr("Закрыть")),
        ):
            button.setText(label)
            button.setAccessibleName(label)
        self._filter()

    def _refresh_profile_note(self):
        profile = getattr(self, "_task_profile", {})
        task = {"program": self.tr("Работа в основном интерфейсе"), "code": self.tr("Работа с кодом")}.get(profile.get("task_kind"))
        if profile.get("task_profile_policy") == "shared":
            heading = self.tr("Все навыки: фильтр по типу задачи отключён.")
        elif task:
            heading = self.tr("Тип задачи: {task}.").format(task=task)
        else:
            heading = ""
        self.profile_note.setText(self.tr(
            "Включение и отключение навыков действует в выбранном профиле Codex для следующих запросов. "
            "История текущего диалога сохраняется."
        ) + (" " + heading if heading else ""))

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()

    def set_service(self, service):
        """Invalidate old context results before loading the new preview."""
        for kind in list(self._jobs):
            self._cancel(kind)
        self._service = service
        self._closed = False
        self._busy = False
        self._skills = []
        self._errors = []
        self._filter()
        self._load_on_show = not self.isVisible()
        if not self._load_on_show:
            self.refresh()

    def classification_text(self, skill):
        parts = []
        modes = skill.get("modes", [])
        if modes:
            parts.append(self.tr("Рекомендованные режимы: {modes}").format(modes=", ".join(self._ports.mode_label(mode) for mode in modes)))
        stages = {"image_analysis": self.tr("Анализ изображения"), "cv_authoring": self.tr("Подготовка обработки"), "code_authoring": self.tr("Подготовка программы")}
        if skill.get("stages"):
            parts.append(self.tr("Этапы работы: {stages}").format(stages=", ".join(stages.get(stage, stage) for stage in skill["stages"])))
        return "\n".join(parts)

    def access_reason_text(self, skill):
        labels = {
            "available": self.tr("Доступен для выбранного типа задачи и режима"),
            "disabled": self.tr("Отключён в профиле или индивидуальном правиле"),
            "source_disabled": self.tr("Источник исключён настройками навыков"),
            "mode_mismatch": self.tr("Не назначен выбранному режиму программы"),
            "agent_mismatch": self.tr("Не назначен выбранному типу задачи"),
            "unclassified": self.tr("Без назначения режиму: разрешён только в общем режиме"),
            "mode_unresolved": self.tr("Режим программы не определён: согласуйте настройки программы"),
            "invalid_metadata": self.tr("Метаданные навыка некорректны"),
            "invalid_content": self.tr("Инструкции навыка недоступны или некорректны"),
        }
        return labels.get(skill.get("access_reason"), "")

    def stop(self):
        self._closed = True
        for kind in list(self._jobs):
            self._cancel(kind)

    def closeEvent(self, event):
        self.stop()
        super().closeEvent(event)
