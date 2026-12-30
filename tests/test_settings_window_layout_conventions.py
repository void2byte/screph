"""Control widths and form fixes of the settings window pages.

On Windows the theme installs no live width guard, and settings pages are
created lazily after the startup pass: their buttons and check boxes spanned
the whole window. The page conventions now apply the theme's width rules.
"""

import gc
from types import SimpleNamespace

from PySide6.QtCore import Qt
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import (
    QCheckBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLayout,
    QLayoutItem,
    QPushButton,
    QSizePolicy,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

import gui.theme as theme


def _layout_item_wrappers():
    gc.collect()
    return {id(obj) for obj in gc.get_objects()
            if isinstance(obj, QLayoutItem) and not isinstance(obj, QLayout)}


class _BaseTabLikePage(QWidget):
    """Settings tabs derived from BaseTab shadow ``layout()`` with an attribute."""

    def __init__(self):
        super().__init__()
        self.layout = QVBoxLayout(self)


def test_lazy_page_buttons_keep_their_width_and_button_rows_are_packed(qtbot):
    page = _BaseTabLikePage()
    qtbot.addWidget(page)
    save = QPushButton("Сохранить настройки")
    option = QCheckBox("Одна GPU на каждый рабочий процесс")
    page.layout.addWidget(option)
    page.layout.addWidget(save)
    row = QHBoxLayout()
    page.layout.addLayout(row)
    for text in ("Импорт своей модели", "Показать путь", "Добавить модель"):
        row.addWidget(QPushButton(text))
    count_before = row.count()
    wrappers_before = _layout_item_wrappers()

    theme.apply_settings_page_conventions(page)
    theme.apply_settings_page_conventions(page)  # repeated on every page switch

    assert save.sizePolicy().horizontalPolicy() == QSizePolicy.Policy.Maximum
    assert option.sizePolicy().horizontalPolicy() == QSizePolicy.Policy.Maximum
    # The row of the BaseTab's own layout is reached and packed exactly once.
    assert row.count() == count_before + 1
    assert not _layout_item_wrappers() - wrappers_before

    page.resize(900, 300)
    page.show()
    qtbot.waitExposed(page)
    assert save.width() == save.sizeHint().width()


def test_rows_arranged_by_their_author_are_not_packed(qtbot):
    host = QWidget()
    qtbot.addWidget(host)
    layout = QVBoxLayout(host)
    status_row = QHBoxLayout()
    layout.addLayout(status_row)
    status_row.addWidget(QLabel("Не настроено"), 1)
    status_row.addWidget(QPushButton("Указать модель…"))
    wrapped_row = QHBoxLayout()
    layout.addLayout(wrapped_row)
    wrapped = QLabel("ML dependencies: не проверено; источник: ScrephData; локально: 6.4 GB")
    wrapped.setWordWrap(True)
    wrapped_row.addWidget(wrapped)
    wrapped_row.addWidget(QPushButton("Зависимости…"))
    counts = (status_row.count(), wrapped_row.count())

    theme.apply_settings_page_conventions(host)

    # A stretch factor already places the button at the right edge, and a
    # wrapped status line wants the width of its row.
    assert (status_row.count(), wrapped_row.count()) == counts


def test_light_theme_is_light_whatever_the_system_scheme(qapp):
    previous_style = qapp.style().objectName()
    previous_palette = QPalette(qapp.palette())
    previous_style_sheet = qapp.styleSheet()
    settings = SimpleNamespace(get_setting=lambda key, default=None: "light")
    try:
        theme.apply_global_theme(qapp, settings_manager=settings)
        window = qapp.palette().color(QPalette.ColorRole.Window)
        text = qapp.palette().color(QPalette.ColorRole.WindowText)
        assert window.name() == "#efefef"
        assert text.lightness() < 64
        assert qapp.palette().color(QPalette.ColorRole.Base).name() == "#ffffff"
    finally:
        qapp.setStyle(previous_style)
        qapp.setPalette(previous_palette)
        qapp.setStyleSheet(previous_style_sheet)


def test_switching_an_inner_tab_applies_the_conventions_to_its_lazy_page(qtbot):
    from gui.main_window import MainWindow

    page = QWidget()
    qtbot.addWidget(page)
    tabs = QTabWidget(page)
    QVBoxLayout(page).addWidget(tabs)
    tabs.addTab(QWidget(), "Настройки")
    lazy_host = QWidget()
    QVBoxLayout(lazy_host)
    tabs.addTab(lazy_host, "Захват")
    created = []
    applied = []

    def build_lazy_page(index):
        if index == 1 and not created:
            button = QPushButton("Снова показывать диалог", lazy_host)
            lazy_host.layout().addWidget(button)
            created.append(button)

    # Like the CV page: the owner builds the subpage in its own handler,
    # connected when the page is constructed, before the window sees it.
    tabs.currentChanged.connect(build_lazy_page)
    stub = SimpleNamespace(_CONVENTION_TABS_PROPERTY=MainWindow._CONVENTION_TABS_PROPERTY)

    def apply_current(_index=-1):
        applied.append(_index)
        MainWindow._apply_page_conventions(stub, page)

    stub._apply_current_page_conventions = apply_current

    MainWindow._apply_page_conventions(stub, page)
    MainWindow._apply_page_conventions(stub, page)  # connects only once
    tabs.setCurrentIndex(1)

    assert applied == [1]
    assert created[0].sizePolicy().horizontalPolicy() == QSizePolicy.Policy.Maximum


def test_crash_session_path_wraps_instead_of_widening_the_logging_page(qtbot):
    from gui.logging_settings_tab import LoggingSettingsTab

    path = (
        r"C:\Users\someone\project\screph-sources\.tmp\settings-long-folder\after\config\logs"
        r"\crash_reports\20260101_120000_000000_pid1234_0123456789abcdef0123456789abcdef"
    )
    unbroken = QLabel("Текущая crash-session: " + path)
    unbroken.setWordWrap(True)
    wrappable = QLabel("Текущая crash-session: " + LoggingSettingsTab._wrappable_path(path))
    wrappable.setWordWrap(True)
    qtbot.addWidget(unbroken)
    qtbot.addWidget(wrappable)

    assert wrappable.text().replace("\u200b", "") == unbroken.text()
    assert wrappable.minimumSizeHint().width() < unbroken.minimumSizeHint().width() / 2


def test_capture_scope_row_has_one_caption_and_the_strategy_helper_stays_hidden(qtbot, tmp_path, monkeypatch):
    from screen_selector.capture.domain import capture_settings
    from screen_selector.capture.domain.capture_settings import CaptureSettings
    from screen_selector.capture.settings.capture_settings_editor import CaptureSettingsEditorWidget
    from screen_selector.capture.settings.capture_strategy_settings import CaptureScopeSettingsWidget
    from screen_selector.cv.timeline import settings as timeline
    from settings_modules.settings_manager import SettingsManager
    from i18n.translation_manager import get_translation_manager

    scope = CaptureScopeSettingsWidget()
    qtbot.addWidget(scope)
    form = scope.findChild(QFormLayout)
    assert form.labelForField(scope.scope_combo) is None

    monkeypatch.setattr(capture_settings, "get_runtime_file", lambda *parts: tmp_path.joinpath(*parts))
    monkeypatch.setattr(timeline, "timeline_settings_path", lambda: tmp_path / "timeline.json")
    manager = SettingsManager(str(tmp_path / "settings.json"))
    get_translation_manager(manager)
    editor = CaptureSettingsEditorWidget(CaptureSettings(settings_manager=manager), settings_manager=manager)
    qtbot.addWidget(editor)
    editor.show()
    qtbot.waitExposed(editor)

    # Only its combo is placed in the source form; shown, the helper laid
    # its own caption and note over the top of the page.
    assert editor.strategy_settings.isHidden()
    assert editor.recording_strategy_combo.isVisible()
    assert editor.recording_strategy_combo.parentWidget() is not editor.strategy_settings
