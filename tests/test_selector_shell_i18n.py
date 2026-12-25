from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from i18n.tools.check_i18n_health import extract_translatable_entries
from screen_selector.selector.main_window import MainWindow
from screen_selector.selector.ui.authoring.menu.presenter import (
    SubjectMenuPresenter,
)
from screen_selector.selector.ui.shell.menu_builder import MenuBuilder


class _TextTarget:
    def __init__(self) -> None:
        self.value = ""

    def setText(self, value: str) -> None:
        self.value = value


class _TitleTarget:
    def __init__(self) -> None:
        self.value = ""

    def setTitle(self, value: str) -> None:
        self.value = value


def test_menu_builder_retranslate_updates_existing_menu_objects(monkeypatch):
    monkeypatch.setattr(
        "screen_selector.selector.ui.shell.menu_builder.QCoreApplication.translate",
        lambda context, source: f"en:{source}",
    )
    menu_attributes = (
        "_selector_view_menu",
        "_selector_edit_menu",
        "_selector_file_menu",
    )
    action_attributes = (
        "_selector_tools_dock_action",
        "_selector_info_dock_action",
        "_selector_capture_dock_action",
        "magnifier_action",
        "fit_image_action",
        "pixel_grid_action",
        "fullscreen_action",
        "tooltips_action",
        "_selector_save_project_action",
        "_selector_save_settings_action",
        "_selector_load_project_action",
    )
    window = SimpleNamespace(
        **{attribute: _TitleTarget() for attribute in menu_attributes},
        **{attribute: _TextTarget() for attribute in action_attributes},
    )

    MenuBuilder.retranslate(window)

    assert window._selector_view_menu.value == "en:&Вид"
    assert window._selector_edit_menu.value == "en:&Правка"
    assert window._selector_file_menu.value == "en:&Файл"
    assert window._selector_tools_dock_action.value == "en:Панель инструментов"
    assert window._selector_load_project_action.value == "en:&Загрузить проект"


def test_main_window_language_refresh_retranslates_menu_and_tools(monkeypatch):
    calls: list[str] = []
    monkeypatch.setattr(
        MenuBuilder,
        "retranslate",
        lambda window: calls.append("menu"),
    )
    monkeypatch.setattr(
        "screen_selector.selector.main_window.retranslate_capture_tabs",
        lambda window: calls.append("capture-tabs"),
    )
    window = SimpleNamespace(
        refresh_program_mode_header=lambda: calls.append("header"),
        undo_router=SimpleNamespace(
            retranslate_ui=lambda: calls.append("undo-router"),
        ),
        history_navigator_widget=SimpleNamespace(
            retranslate_ui=lambda: calls.append("history-navigator"),
        ),
        tools_panel=SimpleNamespace(
            retranslate_ui=lambda: calls.append("tools"),
        ),
        _routed_timeline_widgets=(
            SimpleNamespace(retranslate_ui=lambda: calls.append("timeline")),
        ),
        tools_dock=None,
        info_dock=None,
        capture_dock=None,
        ui_manager=None,
    )

    MainWindow.retranslate_ui(window)

    assert calls[:5] == [
        "header",
        "undo-router",
        "history-navigator",
        "menu",
        "tools",
    ]
    assert "timeline" in calls


def test_info_panel_context_menu_uses_stable_translation_context():
    source_path = Path(
        "screen_selector/selector/ui/authoring/menu/presenter.py"
    )
    references, warnings = extract_translatable_entries(
        source_path.read_text(encoding="utf-8"),
        str(source_path),
    )

    assert not warnings
    assert {
        reference.context
        for reference in references
        if reference.source in {"Выбрать", "Удалить", "Скрыть дерево"}
    } == {"ElementContextMenuController"}


def test_info_panel_context_menu_translator_uses_catalog_context(monkeypatch):
    monkeypatch.setattr(
        "screen_selector.selector.ui.authoring.menu.component.QCoreApplication.translate",
        lambda context, source: f"{context}:{source}",
    )
    controller = SubjectMenuPresenter(SimpleNamespace())

    assert controller.tr("Удалить") == "ElementContextMenuController:Удалить"
