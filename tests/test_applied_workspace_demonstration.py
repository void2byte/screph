"""Workspace demos use native owner actions and export only bounded evidence."""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QComboBox, QMainWindow, QTabWidget, QTreeWidget, QWidget

from application_test_lab.applied_workspace_demo.navigation import (
    HELP_PAGE_KEY, WorkspaceNavigation, selected_voice_evidence,
)
from application_test_lab.journeys.base import AwaitCondition
from application_test_lab.program_overview.navigation import OverviewNavigation


def drive(qtbot, generator):
    while True:
        try:
            yielded = next(generator)
        except StopIteration as stopped:
            return stopped.value
        if isinstance(yielded, AwaitCondition):
            qtbot.waitUntil(yielded.predicate, timeout=1000)
        else:
            qtbot.wait(1)


class Presenter:
    def point(self, widget, **kwargs):
        assert widget.isVisible()
        yield None

    def click(self, widget, *, position):
        # DemoPresentation resolves coordinates after revealing the target.
        QTest.mouseClick(widget, Qt.MouseButton.LeftButton, pos=position())
        yield None


def test_selected_voice_uses_only_existing_owner_and_omits_private_reasons(qtbot):
    combo = QComboBox()
    qtbot.addWidget(combo)
    combo.addItem("Vosk", "vosk")
    observed = []

    class Runtime:
        def probe_capability_readiness(self, provider):
            observed.append(provider)
            return [SimpleNamespace(capability_id="voice.vosk.batch", available=False,
                                    code="model_missing", stale=False,
                                    reason="private path C:/Users/Private/model"),
                    SimpleNamespace(capability_id="voice.openai.batch", available=True,
                                    code="ready", stale=False, reason="private credential")]

    result = selected_voice_evidence(SimpleNamespace(voice_session_runtime=Runtime()),
                                    SimpleNamespace(recognizer_type_combo=combo))
    assert observed == ["vosk"]
    assert result["recognized"] is False and result["audio_sessions"] == 0
    assert result["readiness"] == [{"capability_id": "voice.vosk.batch", "available": False,
                                    "code": "model_missing", "stale": False}]
    assert "private" not in json.dumps(result)


def test_unselected_voice_does_not_probe_all_providers(qtbot):
    combo = QComboBox()
    qtbot.addWidget(combo)
    runtime = SimpleNamespace(probe_capability_readiness=lambda _: pytest.fail("Unselected probe"))
    result = selected_voice_evidence(SimpleNamespace(voice_session_runtime=runtime),
                                    SimpleNamespace(recognizer_type_combo=combo))
    assert result["readiness_observed"] is False


class Languages(QObject):
    language_changed = Signal()

    def get_current_language(self):
        return "ru_RU"


@pytest.fixture
def docs(qtbot, monkeypatch, tmp_path):
    from gui import base_tab
    from gui.docs import data, widget
    from gui.docs.service import DocumentationRefreshService

    languages = Languages()
    monkeypatch.setattr(base_tab, "get_translation_manager", lambda: languages)
    bundle = json.loads(Path("runtime/docs/documentation_cache.json").read_text(encoding="utf-8"))
    monkeypatch.setattr(data, "DOC_CACHE_PATH", tmp_path / "cache.json")
    data.write_doc_cache_payload(bundle)
    data.reload_doc_pages()
    service = DocumentationRefreshService()
    monkeypatch.setattr(service, "start", lambda **_: pytest.fail("No help refresh during demo"))
    monkeypatch.setattr(widget, "get_documentation_service", lambda: service)
    from test_documentation_online_tab import FakeWebView
    monkeypatch.setattr(widget, "DocsWebView", FakeWebView)
    view = widget.DocumentationTab()
    qtbot.addWidget(view)
    view.resize(1100, 760)
    view.show()
    yield view
    service.shutdown()
    data.reload_doc_pages()


def test_concrete_local_article_opens_by_real_tree_click(qtbot, docs):
    nav = WorkspaceNavigation.__new__(WorkspaceNavigation)
    nav.page = docs
    nav._help_mode_state = {}
    nav.ex = SimpleNamespace(presentation=Presenter(), final_evidence={"workspace": {}},
                             settle=lambda _: None,
                             wait=lambda predicate, label, _seconds: AwaitCondition(predicate, label, 0, 0))
    nav.ex.presentation.timing = SimpleNamespace(feedback=0)
    result = drive(qtbot, nav._help())
    assert docs._current_page_key == HELP_PAGE_KEY
    assert docs.nav_tree.currentItem() is docs._tree_items[(HELP_PAGE_KEY, None)]
    assert result[0]["refresh_requested"] is False
    assert len(result[0]["text_sha256"]) == 64
    assert "browser_text" not in result[0]
    assert docs.saved_button.isChecked() and not docs.web_view.active
    nav._restore_help_modes()
    assert docs.interactive_button.isChecked() and docs.web_view.active


@pytest.mark.parametrize("borrowed_window", [True, False])
def test_privacy_tool_uses_native_menu_and_tracks_window_ownership(qtbot, borrowed_window):
    main = QMainWindow()
    main.resize(700, 500)
    menu = main.menuBar().addMenu("Инструменты")
    main.data_privacy_center_action = menu.addAction("Данные и приватность")
    borrowed = QMainWindow(main)
    tabs = QTabWidget(borrowed)
    tabs.addTab(QWidget(), "Возможности")
    data_page = QWidget()
    tabs.addTab(data_page, "Данные и приватность")
    borrowed.setCentralWidget(tabs)
    borrowed.data_table = QTreeWidget(data_page)
    borrowed.data_table.resize(300, 200)
    if borrowed_window:
        main._data_privacy_center_window = borrowed

    def open_window():
        main._data_privacy_center_window = borrowed
        borrowed.show()
    main.data_privacy_center_action.triggered.connect(open_window)
    for view in (main, borrowed):
        qtbot.addWidget(view)
    main.show()
    remembered, owned = [], []
    nav = WorkspaceNavigation.__new__(WorkspaceNavigation)
    nav.main_window, nav._menu = main, menu
    nav.ex = SimpleNamespace(done=False, cancel_requested=False, parameters={},
                             presentation=Presenter(), settle=lambda _: None,
                             wait=lambda predicate, label, _seconds: AwaitCondition(predicate, label, 0, 0),
                             cursor=SimpleNamespace(point=lambda *_, **__: 0))
    nav.ex.presentation.timing = SimpleNamespace(before_click=0, pointer_move=0)
    nav._remember_window = remembered.append
    nav._remember_tabs = nav._remember_scrolls = nav._remember_splitters = lambda _: None
    nav._own = owned.append
    nav._maximize_host = lambda window: window.show()
    result = drive(qtbot, nav._tool_dialog("workspace.privacy"))
    assert remembered == ([borrowed] if borrowed_window else [])
    assert owned == ([] if borrowed_window else [borrowed])
    assert tabs.currentIndex() == 1
    assert not menu.isVisible()
    assert result[0]["borrowed"] is borrowed_window and result[0]["mutations"] == 0
    assert result[0]["data_contents_exported"] is False


def test_cleanup_restores_original_help_article_even_after_interrupted_scene(qtbot, docs, monkeypatch):
    original = (docs._current_page_key, docs._current_anchor)
    docs._open_target(HELP_PAGE_KEY, None, sync_tree=True)
    main = QMainWindow()
    menu = main.menuBar().addMenu("Инструменты")
    qtbot.addWidget(main)
    nav = WorkspaceNavigation.__new__(WorkspaceNavigation)
    nav._closed, nav._framing, nav._menu = False, None, menu
    nav._docs_state = (docs, *original)
    restored = []
    monkeypatch.setattr(OverviewNavigation, "close", lambda _: restored.append(True))
    nav.close()
    nav.close()
    assert (docs._current_page_key, docs._current_anchor) == original
    assert restored == [True]
