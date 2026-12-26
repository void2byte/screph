from dataclasses import replace
import hashlib
from io import BytesIO
import json
from pathlib import Path

import pytest
from PySide6.QtCore import QObject, QPoint, Qt, Signal, QUrl, QTranslator
from PySide6.QtGui import QColor, QPalette, QImage, QMovie, QTextCursor, QTextDocument
from PIL import Image

from gui.docs import data
from gui.docs.refresh import DocumentationRefreshResult
from gui.docs.service import DocumentationRefreshService


class Languages(QObject):
    language_changed = Signal()
    current = "ru_RU"

    def get_current_language(self):
        return self.current


class InMemorySettings:
    """Isolated settings contract used by the shared demonstration controls."""

    def __init__(self):
        from application_test_lab.demonstration_preferences import (
            CHARACTER_ENABLED_DEFAULT, CHARACTER_ENABLED_KEY,
            JOKES_ENABLED_DEFAULT, JOKES_ENABLED_KEY,
        )
        self.values = {
            CHARACTER_ENABLED_KEY: CHARACTER_ENABLED_DEFAULT,
            JOKES_ENABLED_KEY: JOKES_ENABLED_DEFAULT,
        }

    def reload_if_changed(self):
        return False

    def get_setting(self, key, default=None, expected_type=None):
        value = self.values.get(key, default)
        if expected_type is not None:
            assert isinstance(value, expected_type)
        return value

    def set_setting(self, key, value):
        assert key in self.values and isinstance(value, bool)
        self.values[key] = value
        return True


class DemoPlayer(QObject):
    state_changed = Signal(bool, str)

    def __init__(self):
        super().__init__()
        self.busy = False
        self.message = ""
        self.starts = []
        self.stops = 0

    def publish(self, busy, message):
        self.busy, self.message = busy, message
        self.state_changed.emit(busy, message)

    def start(self, ids, settings_manager):
        if not self.busy:
            self.starts.append((ids, settings_manager))
            self.publish(True, "Воспроизводится демонстрация")

    def stop(self):
        self.stops += 1
        self.publish(False, "Демонстрация остановлена")


@pytest.fixture
def tab(qtbot, monkeypatch, tmp_path):
    from gui import base_tab
    from gui.docs import widget

    languages = Languages()
    monkeypatch.setattr(base_tab, "get_translation_manager", lambda: languages)
    bundle = json.loads(
        Path("runtime/docs/documentation_cache.json").read_text(encoding="utf-8")
    )
    monkeypatch.setattr(data, "DOC_CACHE_PATH", tmp_path / "cache.json")
    data.write_doc_cache_payload(bundle)
    data.reload_doc_pages()
    service = DocumentationRefreshService()
    monkeypatch.setattr(widget, "get_documentation_service", lambda: service)
    player = DemoPlayer()
    monkeypatch.setattr(widget, "demonstration_playback", lambda: player)
    monkeypatch.setattr("gui.docs.demonstrations.missing_demo_assets", lambda: ())
    monkeypatch.setattr("gui.demonstration_settings.missing_demo_assets", lambda: ())
    view = widget.DocumentationTab(settings_manager=InMemorySettings())
    qtbot.addWidget(view)
    # These regressions exercise the saved reader, without creating a web engine.
    view.saved_button.click()
    view.resize(1100, 760)
    view.show()
    yield view, languages, service
    service.shutdown()
    service.deleteLater()
    data.reload_doc_pages()


@pytest.fixture
def animated_tab(tab, monkeypatch):
    """Explicit local GIF page; shipped interface illustrations use PNG."""
    from gui.docs import widget
    from gui.docs.media import MEDIA_ORIGIN, MEDIA_PREFIX, decode_media, encode_media

    output = BytesIO()
    frames = [Image.new("RGB", (80, 40), color) for color in ("red", "blue")]
    frames[0].save(output, format="GIF", save_all=True, append_images=frames[1:],
                   duration=80, loop=0)
    content = output.getvalue()
    url = MEDIA_ORIGIN + MEDIA_PREFIX + "widget-animation." + hashlib.sha256(content).hexdigest() + ".gif"
    resources = decode_media({url: encode_media(url, content)}, {url})
    original_get_content = widget.get_doc_page_content

    def get_content(page_key, language):
        page, media = original_get_content(page_key, language)
        if page_key == "getting_started":
            image = f'<p><a href="{url}"><img src="{url}" alt="Local animation fixture"></a></p>'
            page = replace(page, html={key: body + image for key, body in page.html.items()})
            media = {**media, **resources}
        return page, media

    monkeypatch.setattr(widget, "get_doc_page_content", get_content)
    return tab


def test_open_topic_shows_a_section_of_the_saved_help(tab, qtbot):
    view, _languages, _service = tab
    # The interactive help was chosen last; without its visible page no web engine starts.
    view.content_tabs.setCurrentWidget(view.demonstrations_group)
    view._set_help_mode(True)
    page = data.get_doc_page("cv_gui_manual")
    section = next(item for item in page.sections if item.titles["en"] == "Models and dependencies")
    view.open_topic(page.key, section.anchor)
    assert view.content_tabs.currentWidget() is view.help_page
    assert view.help_stack.currentWidget() is view.offline_page
    assert (view._current_page_key, view._current_anchor) == (page.key, section.anchor)
    qtbot.waitUntil(lambda: view.browser.verticalScrollBar().value() > 0)


@pytest.mark.parametrize("dark", [False, True])
def test_actual_tree_scroll_language_switch_and_theme(tab, qtbot, qapp, dark):
    view, languages, _service = tab
    palette = view.palette()
    palette.setColor(QPalette.ColorRole.Base, QColor("#202020" if dark else "#ffffff"))
    palette.setColor(QPalette.ColorRole.Text, QColor("#eeeeee" if dark else "#101010"))
    view.setPalette(palette)
    translator = QTranslator()
    for locale, heading, button in (
        ("ru_RU", "Разметка и проект", "Обновить справку"),
        ("en_US", "Markup and project", "Refresh help"),
        ("zh_CN", "标注和项目", "更新帮助"),
    ):
        qapp.removeTranslator(translator)
        assert translator.load(str(Path(f"i18n/{locale}_auto.qm").resolve()))
        qapp.installTranslator(translator)
        languages.current = locale
        languages.language_changed.emit()
        page = data.get_doc_page("user_manual")
        anchor = page.sections[-1].anchor
        item = view._tree_items[(page.key, anchor)]
        view.nav_tree.scrollToItem(item)
        qtbot.mouseClick(
            view.nav_tree.viewport(),
            Qt.MouseButton.LeftButton,
            pos=view.nav_tree.visualItemRect(item).center(),
        )
        qtbot.waitUntil(lambda: view.browser.verticalScrollBar().value() > 0)
        assert view._current_page_key == page.key and view._current_anchor == anchor
        assert heading in view.browser.toPlainText()
        document_html = view.browser.document().toHtml()
        assert ("#202020" if dark else "#ffffff") in document_html
        assert view.refresh_button.accessibleName() == button
        assert view.refresh_button.toolTip() == button
        assert all(
            s.title_for_language(locale) in view.browser.toPlainText()
            for s in page.sections
        )
        # Every tree target survives conversion to Qt's QTextDocument anchors.
        anchor_names = set()
        block = view.browser.document().begin()
        while block.isValid():
            it = block.begin()
            while not it.atEnd():
                fragment = it.fragment()
                anchor_names.update(fragment.charFormat().anchorNames())
                it += 1
            block = block.next()
        assert {s.anchor for s in page.sections} <= anchor_names
        languages.language_changed.emit()
        assert view._current_page_key == page.key and view._current_anchor == anchor
    qapp.removeTranslator(translator)


def test_retry_status_and_local_links(tab, qtbot, monkeypatch):
    view, _languages, service = tab
    calls = []
    monkeypatch.setattr(service, "start", lambda **kw: calls.append(kw))
    qtbot.mouseClick(view.refresh_button, Qt.MouseButton.LeftButton)
    assert calls == [{"force": True}]
    service.running = True
    service.changed.emit()
    assert not view.refresh_button.isEnabled()
    service.running = False
    service.last_result = DocumentationRefreshResult(
        True, False, False, "failed", "offline"
    )
    service.changed.emit()
    assert view.refresh_button.isEnabled()
    assert "Не удалось" in view.refresh_status.text()
    view.browser.anchorClicked.emit(QUrl("docs://user_manual#prompting"))
    assert (
        view._current_page_key == "user_manual" and view._current_anchor == "prompting"
    )
    assert "Разметка и проект" in view.browser.toPlainText()


@pytest.mark.parametrize("dark", [False, True])
def test_bundled_png_images_and_local_viewer(tab, qtbot, monkeypatch, tmp_path, dark):
    from gui.docs import widget

    view, _languages, _service = tab
    view.resize(1440, 960)
    palette = view.palette()
    palette.setColor(QPalette.ColorRole.Base, QColor("#202020" if dark else "#ffffff"))
    palette.setColor(QPalette.ColorRole.Text, QColor("#eeeeee" if dark else "#101010"))
    view.setPalette(palette)
    view._open_target("getting_started", None, sync_tree=True)
    _page, resources = data.get_doc_page_content("getting_started", "ru")
    assert resources and all(url.endswith(".png") for url in resources)
    assert view.browser._used_image_urls() == set(resources)
    assert not view.browser._movies and not view.animation_button.isVisible()
    for url, content in resources.items():
        assert bytes(view.browser.loadResource(QTextDocument.ResourceType.ImageResource, QUrl(url))) == content
        decoded = QImage.fromData(content)
        assert not decoded.isNull()
        assert view.browser._image_sizes[url] == (decoded.width(), decoded.height())
    assert view.browser.horizontalScrollBar().maximum() == 0
    assert view.grab().save(str(tmp_path / "documentation-png.png"))

    external = []
    monkeypatch.setattr(widget.QDesktopServices, "openUrl", lambda target: external.append(target))
    url = next(iter(resources))
    view.browser.anchorClicked.emit(QUrl(url))
    assert not external and len(view.browser._media_dialogs) == 1
    dialog = next(iter(view.browser._media_dialogs))
    qtbot.waitUntil(dialog.isVisible)
    assert dialog._movie is None and dialog._buffer is None
    actual = dialog._image.pixmap().toImage().convertToFormat(QImage.Format.Format_RGBA8888)
    expected = QImage.fromData(resources[url]).convertToFormat(QImage.Format.Format_RGBA8888)
    assert actual == expected and not dialog._pause_button.isVisible()
    view._open_target("program_modes", None, sync_tree=True)
    assert not dialog.isVisible() and view.browser._image_sizes
    assert not view.browser._movies and not view.animation_button.isVisible()


@pytest.mark.parametrize("dark", [False, True])
def test_local_gif_animation_and_viewer(animated_tab, qtbot, monkeypatch, tmp_path, dark):
    from gui.docs import widget

    view, _languages, _service = animated_tab
    view.resize(1440, 960)
    palette = view.palette()
    palette.setColor(QPalette.ColorRole.Base, QColor("#202020" if dark else "#ffffff"))
    palette.setColor(QPalette.ColorRole.Text, QColor("#eeeeee" if dark else "#101010"))
    view.setPalette(palette)
    view._open_target("getting_started", None, sync_tree=True)
    assert view.animation_button.isVisible()
    url, (movie, _buffer) = next(iter(view.browser._movies.items()))
    qtbot.waitUntil(lambda: movie.currentFrameNumber() >= 1, timeout=5000)
    resource = view.browser.document().resource(QTextDocument.ResourceType.ImageResource, QUrl(url))
    assert isinstance(resource, QImage) and not resource.isNull()
    qtbot.mouseClick(view.animation_button, Qt.MouseButton.LeftButton)
    assert movie.state() == QMovie.MovieState.Paused
    assert view.browser.horizontalScrollBar().maximum() == 0

    # Navigate to the explicit fixture through the document's actual image.
    block = view.browser.document().begin()
    while block.isValid():
        iterator = block.begin()
        while not iterator.atEnd():
            fragment = iterator.fragment()
            fmt = fragment.charFormat()
            if fmt.isImageFormat() and fmt.toImageFormat().name() == url:
                cursor = QTextCursor(view.browser.document())
                cursor.setPosition(fragment.position())
                view.browser.setTextCursor(cursor)
                view.browser.ensureCursorVisible()
            iterator += 1
        block = block.next()
    qtbot.wait(50)
    assert view.grab().save(str(tmp_path / "documentation-animation.png"))

    external = []
    monkeypatch.setattr(widget.QDesktopServices, "openUrl", lambda target: external.append(target))
    view.browser.anchorClicked.emit(QUrl(url))
    assert not external
    assert len(view.browser._media_dialogs) == 1
    dialog = next(iter(view.browser._media_dialogs))
    qtbot.waitUntil(dialog.isVisible)
    assert bytes(dialog._buffer.data()) == view.browser._resources[url]
    view._open_target("program_modes", None, sync_tree=True)
    assert not view.animation_button.isVisible() and not dialog.isVisible()
    assert view.browser._image_sizes


def test_practice_entry_uses_host_and_keeps_document_navigation(tab, qtbot):
    view, _languages, _service = tab
    calls = []
    view._open_cv_practice = lambda: calls.append("open") or True
    view.nav_tree.setCurrentItem(view._tree_items[("cv_gui_manual", None)])
    assert view.practice_button.isVisible()
    qtbot.waitUntil(lambda: view.browser.height() > view.height() * 0.7)
    qtbot.mouseClick(view.practice_button, Qt.MouseButton.LeftButton)
    assert calls == ["open"] and not view.practice_status.text()
    assert view._current_page_key == "cv_gui_manual"
    view.browser.anchorClicked.emit(QUrl("practice://selector.cv.edges_intro"))
    assert calls == ["open"]  # Remote HTML cannot trigger application commands.
    view._open_cv_practice = lambda: False
    qtbot.mouseClick(view.practice_button, Qt.MouseButton.LeftButton)
    assert view.practice_status.text() and view.practice_button.isEnabled()
    view.nav_tree.setCurrentItem(view._tree_items[("capture_manual", None)])
    assert not view.practice_button.isVisible()


def test_documentation_practice_reuses_selector_or_ordinary_launcher():
    from types import SimpleNamespace
    from gui.main_window import MainWindow

    calls = []
    panel = SimpleNamespace(open_cv_practice=lambda: calls.append("practice") or True)
    selector = SimpleNamespace(cv_panel_widget=panel, show=lambda: calls.append("show"),
                               raise_=lambda: None, activateWindow=lambda: None)
    host = SimpleNamespace(active_element_selector_provider=lambda: selector,
                           tray_app=SimpleNamespace(show_selector_window=lambda: calls.append("launch") or selector))
    assert MainWindow._open_cv_practice(host)
    assert calls == ["practice", "show"]
    calls.clear()
    host.active_element_selector_provider = lambda: None
    assert MainWindow._open_cv_practice(host)
    assert calls == ["launch", "practice", "show"]


def test_manual_refresh_delivers_result_and_reloads_visible_content(
    tab, qtbot, monkeypatch
):
    from gui.docs import service as service_module

    view, _languages, service = tab

    def update(*, force, cancellation):
        assert force
        payload = data.read_doc_cache_payload()
        for language in data.LANGUAGES:
            page = payload["pages"][0]
            previous = page["titles"][language]
            page["titles"][language] = previous + " NEW"
            page["html"][language] = page["html"][language].replace(
                previous, previous + " NEW"
            )
        payload["source"] = "remote"
        data.validate_doc_cache_payload(payload)
        data.write_doc_cache_payload(payload)
        return DocumentationRefreshResult(True, True, False, "updated")

    monkeypatch.setattr(service_module, "refresh_documentation_from_remote", update)
    with qtbot.waitSignal(service.result_ready, timeout=5000):
        qtbot.mouseClick(view.refresh_button, Qt.MouseButton.LeftButton)
    assert not service.running and view.refresh_button.isEnabled()
    assert "Документация Screph NEW" in view.browser.toPlainText()
    assert "Справка с сайта" in view.refresh_status.text()


def _select_section(view, qtbot, page_key, english_title):
    page = data.get_doc_page(page_key)
    section = next(section for section in page.sections if section.titles["en"] == english_title)
    item = view._tree_items[(page_key, section.anchor)]
    view.nav_tree.scrollToItem(item)
    qtbot.mouseClick(view.nav_tree.viewport(), Qt.MouseButton.LeftButton,
                     pos=view.nav_tree.visualItemRect(item).center())
    assert view._current_anchor == section.anchor
    return item


def test_topic_launch_uses_exact_demo_and_shared_stop_without_html_commands(tab, qtbot):
    view, languages, _service = tab
    player = view._demonstration_player
    controls = view.related_demonstrations
    item = _select_section(view, qtbot, "capture_manual", "Timeline")
    assert not item.icon(0).isNull()
    assert "Шкала времени" in controls.title.text()
    assert [controls.choices.itemData(index) for index in range(controls.choices.count())] == [
        "demo.applied-capture", "demo.video-import", "demo.screen-capture-codex",
    ]
    assert not player.starts
    controls.choices.setFocus()
    qtbot.keyClick(controls.choices, Qt.Key.Key_Down)
    assert controls.choices.currentData() == "demo.video-import"
    languages.current = "en_US"
    languages.language_changed.emit()
    assert controls.choices.currentData() == "demo.video-import"
    assert "Timeline" in controls.title.text()
    qtbot.mouseClick(controls.run_button, Qt.MouseButton.LeftButton)
    assert player.starts == [(("demo.video-import",), view.settings_manager)]
    assert not controls.run_button.isEnabled()
    assert not view.demonstrations_group.run_button.isEnabled()
    item = _select_section(view, qtbot, "capture_manual", "Export frames")
    assert item.icon(0).isNull()
    assert not controls.choices.isVisible()
    assert controls.stop_button.isVisible()
    qtbot.mouseClick(controls.stop_button, Qt.MouseButton.LeftButton)
    assert player.stops == 1
    player.publish(False, "")
    assert not controls.isVisible()
    # Downloaded HTML cannot start playback, even when it names a known route.
    for target in ("demo://demo.video-import", "demonstration://demo.video-import", "docs://demo.video-import"):
        view.browser.anchorClicked.emit(QUrl(target))
    assert len(player.starts) == 1


def test_demonstrations_tab_reuses_catalog_and_preserves_reader_and_selection(tab, qtbot):
    from application_test_lab.demonstrations import DEMONSTRATIONS

    view, languages, _service = tab
    _select_section(view, qtbot, "user_manual", "Creating and editing elements")
    target = (view._current_page_key, view._current_anchor)
    bar = view.content_tabs.tabBar()
    qtbot.mouseClick(bar, Qt.MouseButton.LeftButton, pos=bar.tabRect(1).center())
    group = view.demonstrations_group
    assert group.isVisible() and not view.browser.isVisible()
    assert group.objectName() == "documentationDemonstrations"
    assert [group.demo_list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(group.demo_list.count())] == [
        demo.scenario_id for demo in DEMONSTRATIONS
    ]
    languages.current = "en_US"
    languages.language_changed.emit()
    assert view.content_tabs.currentIndex() == 1
    assert group.selected_ids() == ("demo.program-overview",)
    qtbot.mouseClick(group.run_button, Qt.MouseButton.LeftButton)
    player = view._demonstration_player
    assert player.starts == [(("demo.program-overview",), view.settings_manager)]
    assert not group.run_button.isEnabled() and group.stop_button.isVisible()
    qtbot.mouseClick(bar, Qt.MouseButton.LeftButton, pos=bar.tabRect(0).center())
    assert (view._current_page_key, view._current_anchor) == target
    assert view.related_demonstrations.stop_button.isVisible()
    qtbot.mouseClick(view.related_demonstrations.stop_button, Qt.MouseButton.LeftButton)
    assert player.stops == 1 and group.run_button.isEnabled()


def test_cv_help_links_the_graph_and_programmable_card_demonstrations(tab, qtbot):
    view, _languages, _service = tab
    controls = view.related_demonstrations
    _select_section(view, qtbot, "cv_gui_manual", "Processing graph")
    assert controls.choices.currentData() == "demo.cv-graph"
    _select_section(view, qtbot, "cv_gui_manual", "Operation categories")
    assert controls.choices.findData("demo.cv-code-method") >= 0
    model_index = controls.choices.findData("demo.cv-ai-method")
    assert model_index >= 0
    assert "VLM" in controls.choices.itemText(model_index)
    assert not view._demonstration_player.starts


def test_topic_rechecks_missing_assets_before_launch(tab, qtbot, monkeypatch):
    view, _languages, _service = tab
    controls = view.related_demonstrations
    _select_section(view, qtbot, "cv_gui_manual", "Processing chain")
    assert controls.run_button.isEnabled()
    monkeypatch.setattr("gui.docs.demonstrations.missing_demo_assets", lambda: ("removed fixture",))
    qtbot.mouseClick(controls.run_button, Qt.MouseButton.LeftButton)
    assert not view._demonstration_player.starts
    assert not controls.run_button.isEnabled() and "установщик" in controls.status.text()


def test_demonstrations_tab_stops_hidden_help_animation(animated_tab, qtbot):
    view, _languages, _service = animated_tab
    view._open_target("getting_started", None, sync_tree=True)
    url, (movie, _buffer) = next(iter(view.browser._movies.items()))
    qtbot.waitUntil(lambda: movie.state() == QMovie.MovieState.Running)
    view.content_tabs.setCurrentIndex(1)
    assert movie.state() == QMovie.MovieState.NotRunning
    view.content_tabs.setCurrentIndex(0)
    assert view.browser.isVisible()
    assert movie is view.browser._movies[url][0]
    qtbot.waitUntil(lambda: movie.state() == QMovie.MovieState.Running)


@pytest.mark.parametrize("dark", [False, True])
def test_documentation_demonstrations_fit_compact_window(tab, qtbot, tmp_path, qapp, dark):
    view, _languages, _service = tab
    view.resize(800, 600)
    from types import SimpleNamespace
    from gui.theme import apply_global_theme
    old_palette, old_style, old_sheet = qapp.palette(), qapp.style().objectName(), qapp.styleSheet()
    settings = SimpleNamespace(get_setting=lambda key, default=None:
                               ('dark' if dark else 'light') if key == 'ui.theme' else default)
    try:
        apply_global_theme(qapp, settings)
        _select_section(view, qtbot, "cv_gui_manual", "One operation")
        qtbot.waitUntil(lambda: view.browser.height() > 350)
        qtbot.waitUntil(lambda: view.browser.verticalScrollBar().value() > 0)
        controls = view.related_demonstrations
        assert controls.title.geometry().center().y() == controls.choices.geometry().center().y()
        assert controls.choices.geometry().right() < controls.run_button.geometry().left()
        assert controls.run_button.width() == controls.run_button.sizeHint().width()
        for control in (controls.choices, controls.run_button, view.nav_tree, view.browser):
            assert control.isVisible()
            assert view.rect().contains(control.mapTo(view, QPoint(0, 0)))
            assert view.rect().contains(control.mapTo(view, control.rect().bottomRight()))
        assert view.grab().save(str(tmp_path / "documentation-topic.png"))
        view.content_tabs.setCurrentIndex(1)
        group = view.demonstrations_group
        qtbot.waitUntil(lambda: group.demo_list.height() > 200)
        assert view.rect().contains(group.run_button.mapTo(view, group.run_button.rect().bottomRight()))
        assert view.grab().save(str(tmp_path / "documentation-demonstrations.png"))
    finally:
        qapp.setStyle(old_style)
        qapp.setPalette(old_palette)
        qapp.setStyleSheet(old_sheet)


def test_documentation_factory_passes_application_settings(tab):
    from types import SimpleNamespace
    from gui.main_window import MainWindow
    from unittest.mock import patch

    settings = object()
    practice = lambda: True
    with patch("gui.docs.widget.DocumentationTab") as factory:
        MainWindow._create_documentation_tab(SimpleNamespace(settings_manager=settings, _open_cv_practice=practice))
    factory.assert_called_once_with(settings_manager=settings, open_cv_practice=practice)


def test_demonstration_navigation_exposes_reader_and_remembers_catalog_tab(tab, qtbot):
    from types import SimpleNamespace
    from PySide6.QtWidgets import QListWidget
    from application_test_lab.program_overview.navigation import OverviewNavigation

    view, _languages, _service = tab
    view.content_tabs.setCurrentIndex(1)
    nav_list = QListWidget()
    qtbot.addWidget(nav_list)
    nav_list.addItem("Documentation")
    navigation = object.__new__(OverviewNavigation)
    navigation.main_window = SimpleNamespace(
        _page_specs=[{"attr": "documentation_tab"}], _nav_items=[(nav_list.item(0), 0)],
        nav_list=nav_list, _page_widget_for_attr=lambda _attr: view,
    )
    navigation._tab_state, navigation._scroll_state, navigation._help_mode_state = {}, {}, {}
    assert navigation._open_main_page("documentation_tab") is view
    assert view.content_tabs.currentWidget() is view.help_page
    assert view.browser.isVisible()
    assert navigation._tab_state[view.content_tabs] == 1
