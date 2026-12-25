"""One menu description for the native tray and the inert settings preview."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from PySide6.QtCore import QCoreApplication
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QMenu



def quick_action_labels() -> dict[str, str]:
    return {
        "projects": QCoreApplication.translate("TrayMenu", "Проекты…"), "learning": QCoreApplication.translate("TrayMenu", "Датасеты и обучение"),
        "agent": QCoreApplication.translate("TrayMenu", "Агент"), "code": QCoreApplication.translate("TrayMenu", "Screph Code"),
        "automation": QCoreApplication.translate("TrayMenu", "Менеджер автоматизации"), "voice": QCoreApplication.translate("TrayMenu", "Голосовой интерфейс"),
        "components": QCoreApplication.translate("TrayMenu", "Компоненты и среды"), "documentation": QCoreApplication.translate("TrayMenu", "Документация"),
        "recognition": QCoreApplication.translate("TrayMenu", "Сервер распознавания"),
    }


@dataclass(frozen=True)
class MenuEntry:
    command: str = ""
    text: str = ""
    enabled: bool = True
    hint: str = ""
    children: tuple["MenuEntry", ...] = ()
    separator: bool = False
    checked: bool | None = None


SEPARATOR = MenuEntry(separator=True)


def recording_labels(state: str) -> tuple[str, str]:
    return {
        "idle": (QCoreApplication.translate("TrayMenu", "Запись не идёт"), QCoreApplication.translate("TrayMenu", "Начать запись")),
        "starting": (QCoreApplication.translate("TrayMenu", "Подготовка записи…"), QCoreApplication.translate("TrayMenu", "Подготовка записи…")),
        "recording": (QCoreApplication.translate("TrayMenu", "Идёт запись"), QCoreApplication.translate("TrayMenu", "Приостановить запись")),
        "paused": (QCoreApplication.translate("TrayMenu", "Запись на паузе"), QCoreApplication.translate("TrayMenu", "Продолжить запись")),
        "stopping": (QCoreApplication.translate("TrayMenu", "Завершение записи…"), QCoreApplication.translate("TrayMenu", "Завершение записи…")),
        "unavailable": (QCoreApplication.translate("TrayMenu", "Запись недоступна для текущего источника"), QCoreApplication.translate("TrayMenu", "Открыть захват")),
        "closed": (QCoreApplication.translate("TrayMenu", "Рабочее окно закрыто"), QCoreApplication.translate("TrayMenu", "Открыть рабочее окно для записи")),
    }.get(state, (QCoreApplication.translate("TrayMenu", "Состояние записи неизвестно"), QCoreApplication.translate("TrayMenu", "Открыть захват")))


def describe_menu(preferences: dict, state: dict) -> tuple[MenuEntry, ...]:
    """Consume snapshots only: never open a module or inspect project paths here."""
    shortcuts = state.get("shortcuts", {})
    def action(command, text, enabled=True, hint=""):
        shortcut = shortcuts.get(command, "")
        return MenuEntry(command, text + ("\t" + shortcut if shortcut else ""), enabled, hint)
    recording = state.get("recording", "closed")
    status, record_action = recording_labels(recording)
    entries = [
        action("tray.open_workspace", QCoreApplication.translate("TrayMenu", "Открыть Screph")),
        action("settings", QCoreApplication.translate("TrayMenu", "Настройки")),
        action("hide", QCoreApplication.translate("TrayMenu", "Скрыть окна в трей"), state.get("can_hide", False),
               QCoreApplication.translate("TrayMenu", "Программа и фоновые задачи продолжат работу")),
        SEPARATOR,
        action("tray.screenshot", QCoreApplication.translate("TrayMenu", "Снимок экрана: область, окно или экран"), state.get("capture_available", False)),
        MenuEntry("recording_status", status, False),
        action("tray.record", record_action, recording not in {"starting", "stopping"}),
        action("tray.stop", QCoreApplication.translate("TrayMenu", "Остановить запись"), recording in {"starting", "recording", "paused"}),
    ]
    labels = quick_action_labels()
    routes = state.get("routes", {})
    quick = tuple(action("quick." + key, labels[key], routes.get(key, (True, ""))[0],
                         routes.get(key, (True, ""))[1])
                  for key in preferences.get("tray.quick_actions", []) if key in labels)
    if quick:
        entries += [SEPARATOR]
        entries += list(quick) if preferences.get("tray.menu_profile") == "extended" else [
            MenuEntry("quick", QCoreApplication.translate("TrayMenu", "Быстрые действия"), children=quick)]
    if preferences.get("tray.recent_projects_enabled"):
        recent = tuple(MenuEntry("recent:" + str(row["path"]),
                                 " ".join(str(row.get("name") or QCoreApplication.translate("TrayMenu", "Проект")).split())[:120].replace("&", "&&"),
                                 hint=str(row.get("path") or ""))
                       for row in state.get("recent", ()))
        entries.append(MenuEntry("recent", QCoreApplication.translate("TrayMenu", "Недавние проекты"), children=recent or (
            MenuEntry("recent.empty", QCoreApplication.translate("TrayMenu", "История проектов пуста"), False),)))
    entries += [SEPARATOR, action("tray.settings", QCoreApplication.translate("TrayMenu", "Настройки трея")),
                action("hotkeys", QCoreApplication.translate("TrayMenu", "Горячие клавиши…"))]
    if preferences.get("tray.menu_profile") == "extended":
        entries += [action("annotation", QCoreApplication.translate("TrayMenu", "Настройки разметки")),
                    MenuEntry("language", QCoreApplication.translate("TrayMenu", "Язык"), children=tuple(
                        MenuEntry("language:" + code, name, checked=code == state.get("language"))
                        for name, code in state.get("languages", ())))]
    entries += [SEPARATOR, action("exit", QCoreApplication.translate("TrayMenu", "Выйти из Screph"))]
    return tuple(entries)


def populate_menu(menu: QMenu, entries: tuple[MenuEntry, ...],
                  dispatch: Callable[[str], object] | None = None) -> dict[str, QAction]:
    """Without dispatch every item remains inspectable and has no side effects."""
    actions = {}
    for entry in entries:
        if entry.separator:
            menu.addSeparator()
            continue
        if entry.children:
            submenu = QMenu(entry.text, menu)
            actions.update(populate_menu(submenu, entry.children, dispatch))
            item = menu.addMenu(submenu)
        else:
            item = menu.addAction(entry.text)
            if dispatch is not None:
                item.triggered.connect(lambda _checked=False, command=entry.command: dispatch(command))
        item.setObjectName(entry.command)
        item.setEnabled(entry.enabled)
        if entry.checked is not None:
            item.setCheckable(True)
            item.setChecked(entry.checked)
        item.setToolTip(entry.hint)
        item.setStatusTip(entry.hint)
        actions[entry.command] = item
    return actions
