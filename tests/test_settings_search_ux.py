"""Keyboard navigation must use the current query, even during debounce."""

from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt

from gui.search.widget import SettingsSearchWidget


@pytest.fixture
def search_widget(qtbot):
    widget = SettingsSearchWidget()
    qtbot.addWidget(widget)

    def search(query, **_options):
        if query not in {"first", "second"}:
            return []
        return [SimpleNamespace(
            entry=SimpleNamespace(
                source_text=query,
                display_page=query,
                page_index=1 if query == "first" else 2,
                translation="",
                target_contexts=(),
            ),
            score=100,
        )]

    widget._index = SimpleNamespace(search=search)
    widget._debounce.setInterval(60_000)
    widget.show()
    return widget


def test_enter_searches_current_text_before_navigating(qtbot, search_widget):
    navigated = []
    search_widget.navigate_to_target.connect(lambda entry: navigated.append(entry.page_index))
    qtbot.keyClicks(search_widget.search_input, "first")
    qtbot.keyClick(search_widget.search_input, Qt.Key.Key_Return)
    assert navigated == [1]
    assert not search_widget._debounce.isActive()

    search_widget.search_input.selectAll()
    qtbot.keyClicks(search_widget.search_input, "second")
    assert search_widget.results_list.count() == 0
    qtbot.keyClick(search_widget.search_input, Qt.Key.Key_Return)
    assert navigated == [1, 2]


def test_down_searches_then_selects_current_query(qtbot, search_widget):
    navigated = []
    search_widget.navigate_to_target.connect(lambda entry: navigated.append(entry.page_index))
    qtbot.keyClicks(search_widget.search_input, "second")
    qtbot.keyClick(search_widget.search_input, Qt.Key.Key_Down)
    assert search_widget.results_list.currentRow() == 0
    qtbot.keyClick(search_widget.results_list, Qt.Key.Key_Return)
    assert navigated == [2]


def test_clear_immediately_removes_actionable_results(qtbot, search_widget):
    qtbot.keyClicks(search_widget.search_input, "first")
    qtbot.keyClick(search_widget.search_input, Qt.Key.Key_Down)
    assert search_widget.results_list.count() == 1
    search_widget.search_input.clear()
    assert search_widget.results_list.count() == 0
    assert search_widget.results_list.isHidden()
    assert search_widget._hint_label.isHidden()
    assert not search_widget._debounce.isActive()


def test_double_click_navigates_only_once(qtbot, search_widget):
    navigated = []
    search_widget.navigate_to_target.connect(lambda entry: navigated.append(entry.page_index))
    qtbot.keyClicks(search_widget.search_input, "second")
    qtbot.keyClick(search_widget.search_input, Qt.Key.Key_Down)
    item = search_widget.results_list.item(0)
    position = search_widget.results_list.visualItemRect(item).center()
    viewport = search_widget.results_list.viewport()
    qtbot.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=position)
    qtbot.mouseDClick(viewport, Qt.MouseButton.LeftButton, pos=position)
    assert navigated == [2]


def _index(monkeypatch, rows):
    """An index over explicit rows: (source, english, page, is_label, display page)."""
    from gui.search import index as search_index

    monkeypatch.setattr(search_index, "ENTRIES", rows)
    monkeypatch.setattr(search_index, "EXTRA_TRANSLATIONS", {})
    monkeypatch.setattr(search_index, "TARGET_CONTEXTS", {(row[0], row[2]): () for row in rows})
    return search_index.SettingsSearchIndex()


def _found(index, query, **options):
    return [(result.entry.source_text, result.score) for result in index.search(query, **options)]


def test_query_matches_without_the_yo_letter_and_without_label_punctuation(monkeypatch):
    index = _index(monkeypatch, [
        ("Упрощённый режим", "Simplified mode", 1, True, "Общие настройки"),
        ("Тема интерфейса:", "Interface theme:", 1, True, "Общие настройки"),
        ("Темная", "Dark", 1, True, "Общие настройки"),
    ])
    assert _found(index, "упрощенный") == [("Упрощённый режим", 80)]
    assert _found(index, "упрощённый режим") == [("Упрощённый режим", 100)]
    assert _found(index, "тёмная") == [("Темная", 100)]
    assert _found(index, "тема интерфейса")[0] == ("Тема интерфейса:", 100)
    assert _found(index, "INTERFACE THEME")[0] == ("Тема интерфейса:", 100)


def test_a_word_of_the_label_ranks_above_a_fragment_inside_another_word(monkeypatch):
    index = _index(monkeypatch, [
        ("Скорость автоперемещения:", "Auto-pan speed:", 1, True, "Выделение"),
        ("Файл еще не проверен.", "The file is not checked yet.", 2, False, "Компоненты"),
        ("Автопересчёт результата", "Recalculate the result", 3, True, "Обработка"),
        ("Сохранять данные результата", "Keep result data", 3, True, "Обработка"),
        ("Включает сценарий, где система выбирает операцию", "Lets the system choose", 3, False, "Обработка"),
        ("Тема интерфейса:", "Interface theme:", 4, True, "Общие"),
    ])
    # The whole word in a description precedes the fragment inside a label.
    assert _found(index, "еще") == [("Файл еще не проверен.", 40), ("Скорость автоперемещения:", 35)]
    # Part of a compound word still finds its setting.
    assert _found(index, "пересчет") == [("Автопересчёт результата", 35)]
    # Every word of the query found outranks one word found.
    assert _found(index, "пересчет результата") == [
        ("Автопересчёт результата", 35), ("Сохранять данные результата", 30)]
    assert _found(index, "тема") == [
        ("Тема интерфейса:", 80), ("Включает сценарий, где система выбирает операцию", 25)]
    assert _found(index, "{") == []


def test_a_match_only_in_another_language_ranks_below_the_shown_text(monkeypatch):
    index = _index(monkeypatch, [
        ("Модели SAM", "SAM models", 1, True, "Модели"),
        ("Та же папка на кластере:", "Same folder on the cluster:", 2, True, "Обучение"),
    ])
    shown = lambda entry: entry.source_text  # noqa: E731 - the interface is in Russian
    assert _found(index, "sam", shown=shown) == [("Модели SAM", 60), ("Та же папка на кластере:", 40)]
    # Without the shown text every language counts equally, as for a direct lookup.
    assert dict(_found(index, "sam")) == {"Модели SAM": 80, "Та же папка на кластере:": 80}
    english = lambda entry: entry.translation  # noqa: E731
    assert _found(index, "same folder", shown=english)[0] == ("Та же папка на кластере:", 80)


@pytest.fixture
def many_results(qtbot):
    from gui.search.widget import PAGE_ROLE  # noqa: F401 - the role must exist

    widget = SettingsSearchWidget()
    qtbot.addWidget(widget)

    def search(query, **_options):
        count = {"few": 2, "many": 12, "flood": 40}.get(query, 0)
        return [SimpleNamespace(
            entry=SimpleNamespace(
                source_text=f"{query} setting number {row} with a long descriptive caption",
                display_page="Настройки компьютерного зрения > Управление моделями",
                page_index=row + 1, translation="", target_contexts=(),
            ),
            score=100 if row == 0 else 40,
        ) for row in range(min(count, _options.get("max_results", 30)))]

    widget._index = SimpleNamespace(search=search)
    widget._debounce.setInterval(60_000)
    widget.resize(190, 420)
    widget.show()
    return widget


def test_result_rows_show_the_setting_first_and_fit_the_narrow_column(qtbot, many_results):
    from gui.search.widget import MAX_VISIBLE_RESULTS, PAGE_ROLE

    widget = many_results
    qtbot.keyClicks(widget.search_input, "few")
    widget._do_search()
    results = widget.results_list
    item = results.item(0)
    # The setting leads; its page is a separate, second line.
    assert item.text().startswith("few setting number 0")
    assert item.data(PAGE_ROLE) == "Настройки компьютерного зрения > Управление моделями"
    assert "Управление моделями" in item.data(Qt.ItemDataRole.AccessibleTextRole)
    assert results.horizontalScrollBarPolicy() == Qt.ScrollBarPolicy.ScrollBarAlwaysOff
    row_height = results.sizeHintForRow(0)
    assert row_height >= 2 * results.fontMetrics().height()
    assert results.height() == 2 * row_height + 2 * results.frameWidth()  # as tall as two results

    widget.search_input.selectAll()
    qtbot.keyClicks(widget.search_input, "many")
    widget._do_search()
    assert results.count() == 12
    assert results.height() == MAX_VISIBLE_RESULTS * row_height + 2 * results.frameWidth()
    assert widget._hint_label.text().endswith("12")


def test_enter_opens_the_best_result_and_a_cut_list_says_so(qtbot, many_results):
    from gui.search.widget import RESULT_LIMIT

    widget = many_results
    navigated = []
    widget.navigate_to_target.connect(lambda entry: navigated.append(entry.page_index))
    qtbot.keyClicks(widget.search_input, "many")
    qtbot.keyClick(widget.search_input, Qt.Key.Key_Return)
    assert navigated == [1]  # the first, best match, without a trip into the list
    assert widget.results_list.currentRow() == 0

    widget.search_input.selectAll()
    qtbot.keyClicks(widget.search_input, "flood")
    widget._do_search()
    assert widget.results_list.count() == RESULT_LIMIT
    assert str(RESULT_LIMIT) in widget._hint_label.text()
    assert widget._hint_label.text() != widget.tr("Найдено: {count}").format(count=RESULT_LIMIT)
