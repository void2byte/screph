import gui.theme as theme
import pytest
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication, QComboBox, QSizePolicy, QVBoxLayout, QWidget


_APP = QApplication.instance() or QApplication([])


class _FakeApp:
    def __init__(self, widgets):
        self._widgets = list(widgets)
        self.installed_filters = []

    def installEventFilter(self, event_filter):
        self.installed_filters.append(event_filter)

    def allWidgets(self):
        return list(self._widgets)


def test_install_control_width_guard_skips_live_filter_when_disabled(monkeypatch):
    widgets = [object(), object()]
    app = _FakeApp(widgets)
    calls = []

    monkeypatch.setattr(theme, "_CONTROL_WIDTH_GUARD", None)
    monkeypatch.setattr(theme, "_should_install_live_control_width_guard", lambda: False)
    monkeypatch.setattr(
        theme,
        "_apply_control_width_rules",
        lambda widget: calls.append(widget),
    )

    theme._install_control_width_guard(app)

    assert app.installed_filters == []
    assert calls == widgets
    assert theme._CONTROL_WIDTH_GUARD is None


def test_compact_combo_control_preserves_popup_constraints():
    combo = QComboBox()
    combo.view().setMaximumWidth(450)

    theme._constrain_control_width(combo)

    assert combo.maximumWidth() == 300
    assert combo.view().maximumWidth() == 450


def test_a_list_marked_for_the_whole_row_takes_it(qtbot):
    host = QWidget()
    qtbot.addWidget(host)
    host.setStyleSheet(theme.GLOBAL_THEME_RULES)
    layout, usual, whole = QVBoxLayout(host), QComboBox(host), QComboBox(host)
    whole.setProperty(theme._FULL_WIDTH, True)
    for combo in (usual, whole):
        combo.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        layout.addWidget(combo)
        theme._constrain_control_width(combo)
    host.resize(700, 120)
    host.show()
    qtbot.waitExposed(host)
    assert usual.width() <= 302 and whole.width() > 600


@pytest.mark.parametrize("mode", ["light", "dark"])
@pytest.mark.parametrize("long_label", [
    "Capture configuration with detailed metadata",
    "Very long named capture or processing configuration / default model on the current workstation",
])
def test_long_combo_popup_uses_screen_width_without_expanding_the_form(qtbot, qapp, mode, long_label):
    previous_style = qapp.style().objectName()
    previous_palette = qapp.palette()
    previous_sheet = qapp.styleSheet()
    previous_font = qapp.font()
    host = QWidget()
    qtbot.addWidget(host)
    combo = QComboBox(host)
    combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    combo.setMinimumContentsLength(12)
    combo.addItems(["Short", long_label])
    QVBoxLayout(host).addWidget(combo)

    class Settings:
        def get_setting(self, _key, default=None):
            return mode

    try:
        qapp.setFont(QFont("Segoe UI", 12))
        theme.apply_global_theme(qapp, Settings())
        host.resize(700, 180)
        host.show()
        qtbot.waitExposed(host)
        combo.showPopup()
        qapp.processEvents()

        screen = combo.screen().availableGeometry()
        assert host.width() == 700
        assert combo.width() <= 302
        assert combo.view().width() > 300
        assert combo.view().window().width() <= screen.width()
        popup_chrome = combo.view().window().width() - combo.view().viewport().width()
        required_width = min(combo.view().sizeHintForColumn(0), screen.width() - popup_chrome)
        assert combo.view().viewport().width() >= required_width
        assert combo.view().maximumWidth() == 16777215
        assert combo.sizeAdjustPolicy() == QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        assert combo.minimumContentsLength() == 12
    finally:
        combo.hidePopup()
        host.close()
        qapp.setStyle(previous_style)
        qapp.setPalette(previous_palette)
        qapp.setStyleSheet(previous_sheet)
        qapp.setFont(previous_font)


def _layout_item_wrappers():
    """Python wrappers of QLayoutItem objects that are not layouts themselves."""
    import gc

    from PySide6.QtWidgets import QLayout, QLayoutItem

    gc.collect()
    return {id(obj): obj for obj in gc.get_objects()
            if isinstance(obj, QLayoutItem) and not isinstance(obj, QLayout)}


def _action_rows(qtbot):
    from PySide6.QtWidgets import (
        QDialogButtonBox, QHBoxLayout, QLabel, QLineEdit, QPushButton,
    )

    host = QWidget()
    qtbot.addWidget(host)
    outer = QVBoxLayout(host)
    rows = {}

    def row(name, *widgets, stretch=False, nested=False, opt_out=False):
        layout = QHBoxLayout()
        for widget in widgets:
            layout.addWidget(widget)
        if stretch:
            layout.addStretch(1)
        if nested:
            layout.addLayout(QHBoxLayout())
        if opt_out:
            layout.setProperty(theme._ACTION_ROW_OPT_OUT, True)
        outer.addLayout(layout)
        rows[name] = layout

    row("buttons", QPushButton("A"), QPushButton("B"))
    row("label_and_button", QLabel("L"), QPushButton("C"), QComboBox())
    row("already_stretched", QPushButton("D"), stretch=True)
    row("labels_only", QLabel("M"), QLabel("N"))
    row("with_editor", QPushButton("E"), QLineEdit())
    row("with_nested_layout", QPushButton("F"), nested=True)
    row("opted_out", QPushButton("G"), QPushButton("H"), opt_out=True)
    row("empty")
    box = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    outer.addWidget(box)
    return host, rows, box


def test_action_rows_are_packed_by_the_same_rule_without_wrapping_layout_items(qtbot):
    host, rows, _box = _action_rows(qtbot)
    counts = {name: layout.count() for name, layout in rows.items()}
    before = _layout_item_wrappers()

    theme._apply_control_width_rules(host)

    packed = {name for name, layout in rows.items() if layout.property(theme._ACTION_ROW_PACKED)}
    assert packed == {"buttons", "label_and_button"}
    for name, layout in rows.items():
        assert layout.count() == counts[name] + (1 if name in packed else 0), name
    # A second pass neither packs again nor adds another stretch.
    theme._apply_control_width_rules(host)
    assert rows["buttons"].count() == counts["buttons"] + 1
    # The rule was decided without creating Python wrappers of layout items.
    assert not set(_layout_item_wrappers()) - set(before)


def test_child_widget_rows_are_packed_when_the_child_itself_is_handled(qtbot):
    from PySide6.QtWidgets import QHBoxLayout, QPushButton

    host = QWidget()
    qtbot.addWidget(host)
    child = QWidget(host)
    QVBoxLayout(host).addWidget(child)
    row = QHBoxLayout(child)
    row.addWidget(QPushButton("A"))
    # Real pages expose their layout as an instance attribute; the walk of the
    # parent must neither fail on it nor stop before other widgets.
    child.layout = row

    theme._apply_control_width_rules(host)
    assert not row.property(theme._ACTION_ROW_PACKED)
    del child.layout
    theme._apply_control_width_rules(child)
    assert row.property(theme._ACTION_ROW_PACKED)


def test_theme_refresh_leaves_no_wrapper_of_an_item_that_qt_replaces(qtbot, qapp):
    """QDialogButtonBox rebuilds its row on a style change; a retained wrapper
    of a deleted item was later returned for an unrelated object."""
    previous_style = qapp.style().objectName()
    previous_palette = qapp.palette()
    previous_sheet = qapp.styleSheet()
    host, _rows, box = _action_rows(qtbot)
    host.show()
    qtbot.waitExposed(host)

    class Settings:
        def __init__(self, mode):
            self.mode = mode

        def get_setting(self, _key, default=None):
            return self.mode

    before = _layout_item_wrappers()
    try:
        for mode in ("dark", "light", "dark"):
            theme.apply_global_theme(qapp, Settings(mode))
            qapp.processEvents()
        created = set(_layout_item_wrappers()) - set(before)
        assert not created
        assert box.layout().count() >= 2  # the row was rebuilt and is intact
    finally:
        host.close()
        qapp.setStyle(previous_style)
        qapp.setPalette(previous_palette)
        qapp.setStyleSheet(previous_sheet)
