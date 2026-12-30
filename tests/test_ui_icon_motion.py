from types import SimpleNamespace

import pytest

from PySide6.QtCore import QCoreApplication, QEvent, QPoint, QPointF, QSize, Qt
from PySide6.QtGui import QEnterEvent, QMouseEvent, QWheelEvent
from PySide6.QtWidgets import (
    QListWidget,
    QListWidgetItem,
    QProxyStyle,
    QPushButton,
    QSpinBox,
    QStyle,
)

import ui_common.icon_motion as icon_motion
from ui_common.assets import load_icon
from ui_common.icon_catalog import ASSET_GLYPHS
from ui_common.icon_motion import install_list_widget_icon_motion, motion_spec_for_source
from ui_common.widget_events import unwatch_widget_events
from voice_control.utils.wheel_event_filter import apply_wheel_filter_to_app


def _enter(button, qapp):
    event = QEnterEvent(QPointF(8, 8), QPointF(8, 8), QPointF(8, 8))
    qapp.sendEvent(button, event)


def _leave(button, qapp):
    qapp.sendEvent(button, QEvent(QEvent.Type.Leave))


def test_motion_policy_is_finite_and_semantic():
    assert motion_spec_for_source("action_refresh.svg").hover_rotation > 0
    assert motion_spec_for_source("play.svg").hover_scale > 1
    assert motion_spec_for_source("nav_training.svg").hover_scale > 1
    assert ASSET_GLYPHS["nav_llm.svg"][0] == "llm_settings"
    assert motion_spec_for_source("app_icon.svg") is None
    assert motion_spec_for_source("SP_MessageBoxWarning") is None


def test_button_icon_animates_on_hover_and_press_without_resizing(qapp, qtbot):
    button = QPushButton()
    qtbot.addWidget(button)
    button.setIcon(load_icon("play.svg"))
    button.setIconSize(QSize(24, 24))
    button.resize(80, 36)
    button.show()
    qtbot.waitExposed(button)

    base_key = button.icon().cacheKey()
    original_size = button.iconSize()
    _enter(button, qapp)
    qtbot.waitUntil(lambda: button.icon().cacheKey() != base_key, timeout=600)
    hover_key = button.icon().cacheKey()
    assert hover_key != base_key
    assert button.iconSize() == original_size

    qtbot.mousePress(button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: button.icon().cacheKey() != hover_key, timeout=600)
    press_key = button.icon().cacheKey()
    assert press_key != hover_key
    assert button.iconSize() == original_size

    qtbot.mouseRelease(button, Qt.MouseButton.LeftButton)
    _leave(button, qapp)
    qtbot.waitUntil(lambda: button.icon().cacheKey() == base_key, timeout=800)
    assert button.icon().cacheKey() == base_key
    assert button.iconSize() == original_size


@pytest.mark.parametrize("source,glyph", [
    ("nav_training.svg", "training"),
    ("load_project.svg", "folder"),
    ("polygon_mode.svg", "polygon"),
    ("workspace_layout.svg", "layout"),
])
def test_mapped_svg_uses_structural_sequence_in_production(
    qapp, qtbot, monkeypatch, source, glyph
):
    rendered = []
    original = icon_motion.sequence_svg_bytes

    def tracked(glyph, ink, accent, size=24, elapsed_ms=0.0, *, clicked=False):
        rendered.append((glyph, float(elapsed_ms), bool(clicked)))
        return original(
            glyph,
            ink,
            accent,
            size,
            elapsed_ms,
            clicked=clicked,
        )

    monkeypatch.setattr(icon_motion, "sequence_svg_bytes", tracked)

    button = QPushButton()
    qtbot.addWidget(button)
    button.setIcon(load_icon(source))
    button.setIconSize(QSize(24, 24))
    button.resize(80, 36)
    button.show()
    qtbot.waitExposed(button)

    base_key = button.icon().cacheKey()
    original_size = button.iconSize()
    _enter(button, qapp)
    qtbot.waitUntil(
        lambda: any(name == glyph and elapsed > 0 for name, elapsed, _ in rendered),
        timeout=800,
    )
    assert button.icon().cacheKey() != base_key
    assert button.iconSize() == original_size

    qtbot.mousePress(button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(
        lambda: any(name == glyph and clicked for name, _, clicked in rendered),
        timeout=800,
    )
    qtbot.mouseRelease(button, Qt.MouseButton.LeftButton)
    _leave(button, qapp)
    qtbot.waitUntil(lambda: button.icon().cacheKey() == base_key, timeout=2200)
    assert button.iconSize() == original_size


def test_motion_follows_runtime_icon_replacement(qapp, qtbot):
    button = QPushButton()
    qtbot.addWidget(button)
    button.setIcon(load_icon("play.svg"))
    button.setIconSize(QSize(24, 24))
    button.show()
    qtbot.waitExposed(button)

    _enter(button, qapp)
    qtbot.wait(50)
    pause_icon = load_icon("pause.svg")
    pause_key = pause_icon.cacheKey()
    button.setIcon(pause_icon)
    qtbot.waitUntil(lambda: button.icon().cacheKey() != pause_key, timeout=600)
    assert button.icon().cacheKey() != pause_key

    _leave(button, qapp)
    qtbot.waitUntil(lambda: button.icon().cacheKey() == pause_key, timeout=800)
    assert button.icon().cacheKey() == pause_key
    assert button.icon().name() == "pause"

    # The app-wide manager must release a controller when Qt destroys its
    # button, including after the button adopted another registered icon.
    transient = QPushButton()
    key = id(transient)
    try:
        transient.setIcon(load_icon("play.svg"))
        transient.show()
        qtbot.waitExposed(transient)
        _enter(transient, qapp)
        manager = icon_motion._manager
        controller = manager._controllers[key]
        transient.setIcon(load_icon("pause.svg"))
        _enter(transient, qapp)
        assert manager._controllers[key] is controller
    finally:
        transient.close()
        transient.deleteLater()
        QCoreApplication.sendPostedEvents(transient, QEvent.Type.DeferredDelete)

    assert key not in manager._controllers
    assert key not in manager._watched_button_ids


class _NoAnimationStyle(QProxyStyle):
    def styleHint(self, hint, option=None, widget=None, returnData=None):
        if hint == QStyle.StyleHint.SH_Widget_Animate:
            return 0
        return super().styleHint(hint, option, widget, returnData)


def test_disabled_and_reduced_motion_buttons_stay_static(qapp, qtbot):
    for disabled, reduced_motion in ((True, False), (False, True)):
        button = QPushButton()
        qtbot.addWidget(button)
        if reduced_motion:
            # Do not hand the widget/application-owned style to QProxyStyle.
            # On Windows/PySide that ownership chain can outlive the test widget
            # and crash a later Qt event loop iteration during teardown.
            button.setStyle(_NoAnimationStyle())
        button.setIcon(load_icon("action_refresh.svg"))
        button.setIconSize(QSize(24, 24))
        button.setDisabled(disabled)
        button.show()
        qtbot.waitExposed(button)
        base_key = button.icon().cacheKey()

        _enter(button, qapp)
        qtbot.wait(160)
        assert button.icon().cacheKey() == base_key


def test_list_item_icon_animates_on_hover_and_press_without_global_filter_expansion(
    qapp, qtbot, monkeypatch
):
    rendered = []
    original = icon_motion.sequence_svg_bytes

    def tracked(glyph, ink, accent, size=24, elapsed_ms=0.0, *, clicked=False):
        rendered.append((glyph, float(elapsed_ms), bool(clicked)))
        return original(
            glyph,
            ink,
            accent,
            size,
            elapsed_ms,
            clicked=clicked,
        )

    monkeypatch.setattr(icon_motion, "sequence_svg_bytes", tracked)

    list_widget = QListWidget()
    qtbot.addWidget(list_widget)
    list_widget.setIconSize(QSize(24, 24))
    item = QListWidgetItem(load_icon("nav_support.svg"), "Support")
    list_widget.addItem(item)
    install_list_widget_icon_motion(list_widget)
    list_widget.resize(220, 80)
    list_widget.show()
    qtbot.waitExposed(list_widget)

    base_key = item.icon().cacheKey()
    rect = list_widget.visualItemRect(item)
    local = QPointF(rect.center())
    global_pos = QPointF(list_widget.viewport().mapToGlobal(rect.center()))
    qapp.sendEvent(
        list_widget.viewport(),
        QMouseEvent(
            QEvent.Type.MouseMove,
            local,
            global_pos,
            Qt.MouseButton.NoButton,
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
        ),
    )
    qtbot.waitUntil(
        lambda: any(glyph == "support" and elapsed > 0 for glyph, elapsed, _ in rendered),
        timeout=1000,
    )
    assert item.icon().cacheKey() != base_key
    assert list_widget.iconSize() == QSize(24, 24)

    qapp.sendEvent(
        list_widget.viewport(),
        QMouseEvent(
            QEvent.Type.MouseButtonPress,
            local,
            global_pos,
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        ),
    )
    qtbot.waitUntil(
        lambda: any(glyph == "support" and clicked for glyph, _, clicked in rendered),
        timeout=1000,
    )
    qapp.sendEvent(
        list_widget.viewport(),
        QMouseEvent(
            QEvent.Type.MouseButtonRelease,
            local,
            global_pos,
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
        ),
    )
    qapp.sendEvent(list_widget.viewport(), QEvent(QEvent.Type.Leave))
    qtbot.waitUntil(lambda: item.icon().cacheKey() == base_key, timeout=2200)
    assert list_widget.iconSize() == QSize(24, 24)


def test_live_icon_motion_restarts_an_already_hovered_navigation_row(qapp, qtbot, tmp_path):
    from application_test_lab.icon_motion_scenario import IconMotionExecution

    list_widget = QListWidget()
    qtbot.addWidget(list_widget)
    list_widget.setIconSize(QSize(24, 24))
    item = QListWidgetItem(load_icon("nav_account.svg"), "Account")
    list_widget.addItem(item)
    install_list_widget_icon_motion(list_widget)
    list_widget.resize(220, 80)
    list_widget.show()
    qtbot.waitExposed(list_widget)

    base_key = item.icon().cacheKey()
    rect = list_widget.visualItemRect(item)
    local = QPointF(rect.center())
    global_pos = QPointF(list_widget.viewport().mapToGlobal(rect.center()))
    hover = QMouseEvent(
        QEvent.Type.MouseMove, local, global_pos,
        Qt.MouseButton.NoButton, Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
    )
    qapp.sendEvent(list_widget.viewport(), hover)
    qtbot.waitUntil(lambda: item.icon().cacheKey() != base_key, timeout=1000)

    window = SimpleNamespace(nav_list=list_widget)
    context = SimpleNamespace(application=SimpleNamespace(main_window=window),
                              workspace_root=tmp_path)
    execution = IconMotionExecution(context)
    execution._main_items = [(item, "account_page")]
    execution._start_main_hover()
    execution.timer.stop()
    assert execution._main_base_key == base_key
    qtbot.waitUntil(
        lambda: item.icon().cacheKey() != execution._main_base_key,
        timeout=1000,
    )
    qapp.sendEvent(list_widget.viewport(), QEvent(QEvent.Type.Leave))
    execution.deleteLater()


def test_list_icon_motion_does_not_change_spinbox_wheel_protection(qapp, qtbot):
    list_widget = QListWidget()
    qtbot.addWidget(list_widget)
    install_list_widget_icon_motion(list_widget)

    spin = QSpinBox()
    qtbot.addWidget(spin)
    spin.setRange(0, 100)
    spin.setValue(50)
    spin.show()
    qtbot.waitExposed(spin)

    wheel_filter = apply_wheel_filter_to_app(qapp)
    event = QWheelEvent(
        QPointF(5, 5),
        QPointF(5, 5),
        QPoint(),
        QPoint(0, 120),
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.ScrollUpdate,
        False,
    )

    try:
        qapp.sendEvent(spin, event)
        assert spin.value() == 50
        assert wheel_filter.get_blocked_count() == 1
    finally:
        unwatch_widget_events(qapp, wheel_filter)
        wheel_filter.deleteLater()


def test_reduced_motion_list_item_stays_static(qapp, qtbot):
    list_widget = QListWidget()
    qtbot.addWidget(list_widget)
    list_widget.setStyle(_NoAnimationStyle())
    list_widget.setIconSize(QSize(24, 24))
    item = QListWidgetItem(load_icon("nav_ai_agent.svg"), "Agent")
    list_widget.addItem(item)
    install_list_widget_icon_motion(list_widget)
    list_widget.resize(220, 80)
    list_widget.show()
    qtbot.waitExposed(list_widget)

    base_key = item.icon().cacheKey()
    point = list_widget.visualItemRect(item).center()
    qapp.sendEvent(
        list_widget.viewport(),
        QMouseEvent(
            QEvent.Type.MouseMove,
            QPointF(point),
            QPointF(list_widget.viewport().mapToGlobal(point)),
            Qt.MouseButton.NoButton,
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
        ),
    )
    qtbot.wait(220)
    assert item.icon().cacheKey() == base_key
