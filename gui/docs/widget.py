from __future__ import annotations

import logging

from ui_common.compact_icons import set_compact_icon

from PySide6.QtCore import QDateTime, QEvent, QLocale, QTimer, Qt, QUrl
from PySide6.QtGui import QDesktopServices, QPalette
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSplitter,
    QStackedWidget,
    QTabWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from gui.base_tab import BaseTab
from ui_common.icons import themed_icon
from gui.demonstration_settings import DemonstrationSettingsGroup
from application_test_lab.demo_playback import demonstration_playback

from .demo_topics import demonstrations_for_topic
from .demonstrations import RelatedDemonstrations
from .presentation import build_page_document
from .browser import DocumentationBrowser
from .web_view import DocsWebView
from .service import get_documentation_service
from .data import (
    get_doc_page_content,
    load_doc_pages,
    normalize_doc_target,
    reload_doc_pages,
    read_doc_cache_payload,
)

logger = logging.getLogger(__name__)


class DocumentationTab(BaseTab):
    def __init__(self, parent=None, *, settings_manager=None, open_cv_practice=None):
        super().__init__(parent)
        self.settings_manager = settings_manager
        self._open_cv_practice = open_cv_practice
        self._current_page_key = "index"
        self._current_anchor: str | None = None
        self._tree_sync_in_progress = False
        self._tree_items: dict[tuple[str, str | None], QTreeWidgetItem] = {}
        self._online_requested = True
        self._web_target_initialized = False
        self._web_loading = False
        self._web_error = ""
        self._web_closed = False
        self._offline_has_animations = False
        self._refresh_service = get_documentation_service()
        self._build_ui()
        self._demonstration_player = demonstration_playback()
        for controls in (self.related_demonstrations, self.demonstrations_group):
            controls.run_requested.connect(self._run_demonstrations)
            controls.stop_requested.connect(self._demonstration_player.stop)
            self._demonstration_player.state_changed.connect(controls.set_playback_state)
            controls.set_playback_state(self._demonstration_player.busy, self._demonstration_player.message)
        self._refresh_service.changed.connect(self._update_refresh_status)
        self._refresh_service.result_ready.connect(self._on_refresh_result)
        self.retranslate_ui()
        self._open_target("index", None, sync_tree=True)
        self._set_help_mode(True)
        application = QApplication.instance()
        if application is not None:
            application.aboutToQuit.connect(self.shutdown)
        self.destroyed.connect(self.web_view.shutdown)

    def _build_ui(self) -> None:
        self.layout.setContentsMargins(0, 0, 0, 0)
        self.content_tabs = QTabWidget(self)
        self.content_tabs.setObjectName("documentation_content_tabs")
        self.layout.addWidget(self.content_tabs)
        self.help_page = QWidget(self.content_tabs)
        help_layout = QVBoxLayout(self.help_page)
        help_layout.setContentsMargins(0, 0, 0, 0)
        self.content_tabs.addTab(self.help_page, "")
        self.demonstrations_group = DemonstrationSettingsGroup(
            self.content_tabs, object_name_prefix="documentation", settings_manager=self.settings_manager)
        self.content_tabs.addTab(self.demonstrations_group, "")
        self.content_tabs.currentChanged.connect(self._sync_web_active)

        toolbar = QHBoxLayout()
        self.back_button = QPushButton(self)
        self.back_button.setObjectName("documentation_web_back")
        self.back_button.setEnabled(False)
        self.back_button.clicked.connect(lambda: self.web_view.go_back())
        self.forward_button = QPushButton(self)
        self.forward_button.setObjectName("documentation_web_forward")
        self.forward_button.setEnabled(False)
        self.forward_button.clicked.connect(lambda: self.web_view.go_forward())
        self.reload_button = QPushButton(self)
        self.reload_button.setObjectName("documentation_web_reload")
        self.reload_button.clicked.connect(self._retry_web)
        for button in (self.back_button, self.forward_button, self.reload_button):
            toolbar.addWidget(button)
        self.online_status = QLabel(self)
        self.online_status.setObjectName("documentation_online_status")
        self.online_status.setWordWrap(True)
        toolbar.addWidget(self.online_status, 1)
        self.refresh_status = QLabel(self)
        self.refresh_status.setObjectName("documentation_refresh_status")
        self.refresh_status.setWordWrap(True)
        self.refresh_button = QPushButton(self)
        self.refresh_button.setObjectName("documentation_refresh")
        self.refresh_button.clicked.connect(self._request_refresh)
        self.animation_button = QPushButton(self)
        self.animation_button.setObjectName("documentation_animations")
        self.animation_button.setCheckable(True)
        self.animation_button.setChecked(True)
        self.animation_button.setVisible(False)
        toolbar.addWidget(self.refresh_status, 1)
        toolbar.addWidget(self.animation_button)
        toolbar.addWidget(self.refresh_button)
        self.interactive_button = QPushButton(self)
        self.interactive_button.setObjectName("documentation_interactive_help")
        self.interactive_button.setCheckable(True)
        self.interactive_button.clicked.connect(self._show_interactive_help)
        self.saved_button = QPushButton(self)
        self.saved_button.setObjectName("documentation_saved_help")
        self.saved_button.setCheckable(True)
        self.saved_button.clicked.connect(lambda: self._set_help_mode(False))
        toolbar.addWidget(self.interactive_button)
        toolbar.addWidget(self.saved_button)
        help_layout.addLayout(toolbar)

        self.help_stack = QStackedWidget(self.help_page)
        self.help_stack.setObjectName("documentation_help_stack")
        self.web_view = DocsWebView(self.help_stack)
        self.web_view.setObjectName("documentation_web_view")
        self.web_view.loaded.connect(self._on_web_loaded)
        self.web_view.loadingChanged.connect(self._on_web_loading_changed)
        self.web_view.navigationChanged.connect(self._on_web_navigation_changed)
        self.web_view.error.connect(self._on_web_error)
        self.web_view.externalLinkRequested.connect(self._open_external_link)
        self.help_stack.addWidget(self.web_view)
        self.offline_page = QWidget(self.help_stack)
        offline_layout = QVBoxLayout(self.offline_page)
        offline_layout.setContentsMargins(0, 0, 0, 0)
        self.help_stack.addWidget(self.offline_page)
        help_layout.addWidget(self.help_stack, 1)

        practice_row = QHBoxLayout()
        self.practice_button = QPushButton(self)
        self.practice_button.setObjectName("documentation_cv_practice")
        self.practice_button.clicked.connect(self._launch_cv_practice)
        self.practice_status = QLabel(self)
        self.practice_status.setWordWrap(True)
        practice_row.addWidget(self.practice_button)
        practice_row.addWidget(self.practice_status, 1)
        offline_layout.addLayout(practice_row)

        self.related_demonstrations = RelatedDemonstrations(self.offline_page)
        offline_layout.addWidget(self.related_demonstrations)

        self.splitter = QSplitter(Qt.Orientation.Horizontal, self)
        self.splitter.setChildrenCollapsible(False)

        self.nav_tree = QTreeWidget(self)
        self.nav_tree.setObjectName("documentation_navigation")
        self.nav_tree.setHeaderHidden(True)
        self.nav_tree.setRootIsDecorated(False)
        self.nav_tree.setIndentation(16)
        self.nav_tree.setMinimumWidth(220)
        self.nav_tree.setMaximumWidth(320)
        self.nav_tree.itemSelectionChanged.connect(self._on_tree_selection_changed)

        self.browser = DocumentationBrowser(self)
        self.browser.setObjectName("documentation_browser")
        self.browser.setOpenLinks(False)
        self.browser.setOpenExternalLinks(False)
        self.browser.anchorClicked.connect(self._on_anchor_clicked)
        self.browser.setStyleSheet("QTextBrowser { border: none; }")
        self.animation_button.toggled.connect(self.browser.set_animations_enabled)
        self.browser.has_animations_changed.connect(self._on_offline_animations_changed)

        self.splitter.addWidget(self.nav_tree)
        self.splitter.addWidget(self.browser)
        self.splitter.setStretchFactor(0, 0)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setSizes([260, 760])

        offline_layout.addWidget(self.splitter, 1)

    def _set_help_mode(self, online: bool, *, keep_error: bool = False) -> None:
        self._online_requested = online
        if not keep_error:
            self._web_error = ""
        self.help_stack.setCurrentWidget(self.web_view if online else self.offline_page)
        self._update_help_controls()
        self._sync_web_active()

    def _sync_web_active(self, *_args) -> None:
        if not hasattr(self, "web_view") or self._web_closed:
            return
        active = (self._online_requested and self.isVisible()
                  and self.content_tabs.currentWidget() is self.help_page)
        if active and not self._web_target_initialized:
            self._web_target_initialized = True
            self.web_view.load_document(
                self._current_language(), self._current_page_key, self._current_anchor)
        self.web_view.set_active(active)

    def _update_help_controls(self, *_args) -> None:
        online = self._online_requested
        self.interactive_button.setChecked(online)
        self.saved_button.setChecked(not online)
        self.back_button.setVisible(online)
        self.forward_button.setVisible(online)
        self.reload_button.setVisible(online or bool(self._web_error))
        self.reload_button.setText(self.tr("Повторить") if self._web_error else self.tr("Перезагрузить"))
        self.online_status.setVisible(online or bool(self._web_error))
        self.refresh_status.setVisible(not online and not self._web_error)
        self.refresh_button.setVisible(not online)
        self.animation_button.setVisible(not online and self._offline_has_animations)
        if self._web_error:
            text = self.tr("Интерактивная справка недоступна. Открыта сохранённая справка.")
        elif self._web_loading:
            text = self.tr("Загрузка интерактивной справки…")
        else:
            text = self.tr("Интерактивная справка сайта")
        self.online_status.setText(text)
        self.online_status.setToolTip(self._web_error)

    def _on_web_loading_changed(self, loading: bool) -> None:
        self._web_loading = loading
        self._update_help_controls()

    def _on_web_navigation_changed(self, can_back: bool, can_forward: bool) -> None:
        self.back_button.setEnabled(can_back)
        self.forward_button.setEnabled(can_forward)

    def _open_external_link(self, url: QUrl) -> None:
        QDesktopServices.openUrl(url)

    def _on_web_error(self, message: str) -> None:
        if self._web_closed or not self._online_requested:
            return
        self._web_error = message
        self._set_help_mode(False, keep_error=True)

    def _on_web_loaded(self, success: bool) -> None:
        if self._web_closed:
            return
        if success:
            self._web_error = ""
            self._update_help_controls()
        elif self._online_requested:
            self._on_web_error(self.tr("Не удалось загрузить страницу сайта."))

    def _retry_web(self) -> None:
        initialized = self._web_target_initialized
        active = (self._online_requested and self.isVisible()
                  and self.content_tabs.currentWidget() is self.help_page)
        if initialized and not active:
            # Queue the retry before resuming, so a pending language change is
            # loaded once instead of being interrupted by a second reload.
            self.web_view.reload()
        self._set_help_mode(True)
        if initialized and active and self._online_requested:
            self.web_view.reload()

    def _show_interactive_help(self) -> None:
        if self._web_error:
            self._retry_web()
        else:
            self._set_help_mode(True)

    def _on_offline_animations_changed(self, has_animations: bool) -> None:
        self._offline_has_animations = has_animations
        self._update_help_controls()

    def shutdown(self) -> None:
        if self._web_closed:
            return
        self._web_closed = True
        self.web_view.shutdown()

    def showEvent(self, event):
        super().showEvent(event)
        self._sync_web_active()

    def hideEvent(self, event):
        super().hideEvent(event)
        if hasattr(self, "web_view"):
            self.web_view.set_active(False)

    def closeEvent(self, event):
        self.shutdown()
        super().closeEvent(event)

    def _current_language(self) -> str:
        return self.translation_manager.get_current_language()

    def _rebuild_tree(self) -> None:
        self._tree_sync_in_progress = True
        try:
            self.nav_tree.clear()
            self._tree_items.clear()
            language_code = self._current_language()

            for page in load_doc_pages():
                top_item = QTreeWidgetItem([page.title_for_language(language_code)])
                top_item.setToolTip(0, top_item.text(0))
                top_item.setData(0, Qt.ItemDataRole.UserRole, page.key)
                top_item.setData(0, Qt.ItemDataRole.UserRole + 1, "")
                self.nav_tree.addTopLevelItem(top_item)
                self._tree_items[(page.key, None)] = top_item
                self._decorate_demo_topic(top_item, page, None)

                for section in page.sections:
                    child = QTreeWidgetItem([section.title_for_language(language_code)])
                    child.setToolTip(0, child.text(0))
                    child.setData(0, Qt.ItemDataRole.UserRole, page.key)
                    child.setData(0, Qt.ItemDataRole.UserRole + 1, section.anchor)
                    top_item.addChild(child)
                    self._tree_items[(page.key, section.anchor)] = child
                    self._decorate_demo_topic(child, page, section.anchor)

                if page.sections:
                    top_item.setExpanded(True)
        finally:
            self._tree_sync_in_progress = False

    def _decorate_demo_topic(self, item, page, anchor):
        if demonstrations_for_topic(page, anchor):
            item.setIcon(0, themed_icon("play"))
            item.setToolTip(0, self.tr("%1\nВыберите раздел, чтобы посмотреть демонстрации по его теме.").replace("%1", item.text(0)))

    def _tree_target_for_current_page(self) -> tuple[str, str | None]:
        if (self._current_page_key, self._current_anchor) in self._tree_items:
            return self._current_page_key, self._current_anchor
        return self._current_page_key, None

    def _sync_tree_selection(self) -> None:
        target = self._tree_target_for_current_page()
        item = self._tree_items.get(target)
        if item is None:
            return

        self._tree_sync_in_progress = True
        try:
            self.nav_tree.setCurrentItem(item)
        finally:
            self._tree_sync_in_progress = False

    def _on_tree_selection_changed(self) -> None:
        if self._tree_sync_in_progress:
            return
        item = self.nav_tree.currentItem()
        if item is None:
            return

        page_key = item.data(0, Qt.ItemDataRole.UserRole)
        anchor = item.data(0, Qt.ItemDataRole.UserRole + 1) or None
        self._open_target(page_key, anchor, sync_tree=False)

    def open_topic(self, page_key: str, anchor: str | None = None) -> None:
        """Show one section. The saved help is used because the site opens at a page of its own."""
        self.content_tabs.setCurrentWidget(self.help_page)
        self._set_help_mode(False)
        self._open_target(page_key, anchor, sync_tree=True)

    def _scroll_to_anchor(self, anchor: str | None) -> None:
        if anchor:
            self.browser.scrollToAnchor(anchor)
            return
        self.browser.verticalScrollBar().setValue(0)

    def _open_target(
        self,
        page_key: str | None,
        anchor: str | None,
        *,
        sync_tree: bool,
    ) -> None:
        normalized_page, normalized_anchor = normalize_doc_target(page_key, anchor)
        self._current_page_key = normalized_page
        self._current_anchor = normalized_anchor
        relevant = normalized_page in {"index", "getting_started", "user_manual", "cv_gui_manual"}
        self.practice_button.setVisible(relevant and self._open_cv_practice is not None)
        self.practice_status.setVisible(relevant and self._open_cv_practice is not None)

        page, media = get_doc_page_content(normalized_page, self._current_language())
        section = next((section for section in page.sections if section.anchor == normalized_anchor), None)
        title = (section or page).title_for_language(self._current_language())
        self.related_demonstrations.set_topic(demonstrations_for_topic(page, normalized_anchor), title)
        self.browser.set_content(
            build_page_document(
                page,
                self._current_language(),
                self.palette(),
            ),
            media,
        )
        QTimer.singleShot(0, self, lambda: self._scroll_to_anchor(self._current_anchor))

        if sync_tree:
            self._sync_tree_selection()

    def _on_anchor_clicked(self, url: QUrl) -> None:
        if self.browser.show_media(url):
            return
        scheme = (url.scheme() or "").lower()
        if scheme in {"http", "https"}:
            QDesktopServices.openUrl(url)
            return

        if scheme == "docs":
            page_key = url.host() or url.path().lstrip("/")
            self._open_target(page_key, url.fragment() or None, sync_tree=True)
            return

        if not scheme:
            if url.path():
                self._open_target(url.path(), url.fragment() or None, sync_tree=True)
                return
            if url.fragment():
                self._open_target(
                    self._current_page_key, url.fragment(), sync_tree=True
                )
                return

        logger.debug("Unhandled documentation link: %s", url.toString())

    def retranslate_ui(self):
        self.content_tabs.setTabText(0, self.tr("Справка"))
        self.content_tabs.setTabText(1, self.tr("Демонстрации"))
        self.content_tabs.setAccessibleName(self.tr("Справка и демонстрации"))
        self.demonstrations_group.retranslate_ui()
        set_compact_icon(self.refresh_button, self.tr("Обновить справку"), glyph="refresh")
        set_compact_icon(self.animation_button, self.tr("Воспроизводить анимации на этой странице"), glyph="image")
        self.practice_button.setText(self.tr("Практика CV: уроки и демонстрации"))
        self.practice_button.setToolTip(self.tr("Открыть упражнение в Selector. Учебное изображение выбирается отдельным действием."))
        self.practice_status.clear()
        self.nav_tree.setAccessibleName(self.tr("Разделы документации"))
        self.browser.setAccessibleName(self.tr("Содержание документации"))
        self.web_view.setAccessibleName(self.tr("Интерактивная документация сайта"))
        self.back_button.setText(self.tr("Назад"))
        self.forward_button.setText(self.tr("Вперёд"))
        self.interactive_button.setText(self.tr("Интерактивная справка"))
        self.saved_button.setText(self.tr("Сохранённая справка"))
        self.interactive_button.setToolTip(self.tr("Открыть полную справку сайта с интерактивными примерами"))
        self.saved_button.setToolTip(self.tr("Читать сохранённую справку без подключения к сайту"))
        self.web_view.set_language(self._current_language())
        self.web_view.set_theme(self.palette().color(QPalette.ColorRole.Base).lightness() < 128)
        self._update_refresh_status()
        self._rebuild_tree()
        self._open_target(self._current_page_key, self._current_anchor, sync_tree=True)
        self._update_help_controls()

    def _run_demonstrations(self, scenario_ids):
        self._demonstration_player.start(scenario_ids, self.settings_manager)

    def _launch_cv_practice(self):
        if self._open_cv_practice is None:
            return
        self.practice_button.setEnabled(False)
        try:
            opened = self._open_cv_practice()
        except Exception:
            logger.exception("Cannot open CV practice from documentation")
            opened = False
        finally:
            self.practice_button.setEnabled(True)
        self.practice_status.setText("" if opened else self.tr(
            "Практика недоступна. Откройте Selector с панелью «Компьютерное зрение» в общем режиме программы."))

    def reload_content(self) -> None:
        reload_doc_pages()
        self.retranslate_ui()

    def _request_refresh(self):
        self._refresh_service.start(force=True)

    def _on_refresh_result(self, result):
        if result.updated:
            self.reload_content()

    def _update_refresh_status(self):
        service = self._refresh_service
        self.refresh_button.setEnabled(not service.running)
        self.refresh_status.setToolTip("")
        if service.running:
            text = self.tr("Обновление справки…")
        elif service.last_result is not None and service.last_result.error_message:
            text = self.tr("Не удалось обновить справку. Открыта сохранённая версия.")
            self.refresh_status.setToolTip(service.last_result.error_message)
        else:
            payload = read_doc_cache_payload()
            text = (
                self.tr("Справка с сайта")
                if payload.get("source") == "remote"
                else self.tr("Справка из поставки")
            )
            date = QDateTime.fromString(
                payload.get("last_success_at") or "", Qt.DateFormat.ISODateWithMs
            )
            if date.isValid():
                text += " · " + QLocale(self._current_language()).toString(
                    date.toLocalTime(), QLocale.FormatType.ShortFormat
                )
        self.refresh_status.setText(text)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (
            QEvent.Type.PaletteChange,
            QEvent.Type.ApplicationPaletteChange,
            QEvent.Type.StyleChange,
        ):
            if not hasattr(self, "web_view"):
                return
            self.web_view.set_theme(self.palette().color(QPalette.ColorRole.Base).lightness() < 128)
            self._open_target(
                self._current_page_key, self._current_anchor, sync_tree=False
            )
