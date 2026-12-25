"""Actual visible support edges, scene mapping and weak widget lifecycle."""
import pytest

from PySide6.QtCore import QCoreApplication, QEvent, QPointF, QRect, Qt
from PySide6.QtGui import QRegion, QTransform
from PySide6.QtWidgets import (QFrame, QGroupBox, QLineEdit, QPushButton,
                               QScrollArea, QStyle, QStyleOptionGroupBox, QWidget)

from screph_character.activity_surfaces import (choose_landing, is_valid_landing,
        landing_under_feet, resolve_landing)
from screph_character.robot_actor import RobotActor
from screph_character.robot_interactions.geometry import Point, Rect, body_rect, colliding, inside


@pytest.fixture
def surface(qtbot):
    host = QWidget()
    host.resize(800, 600)
    qtbot.addWidget(host)
    actor = RobotActor(host)
    actor.timer.stop()
    host.show()
    actor.show()
    qtbot.waitExposed(host)
    yield host, actor
    actor.stop()


def control(host, *, x=250, y=250, width=180, kind=QPushButton):
    widget = kind(host)
    widget.setGeometry(x, y, width, 40)
    widget.setObjectName("landingControl")
    widget.show()
    return widget


def activity(widget):
    rect = widget.geometry()
    return Rect(rect.x(), rect.y(), rect.x() + rect.width(), rect.y() + rect.height())


@pytest.mark.parametrize("kind", [QPushButton, QLineEdit])
def test_button_and_field_supply_a_real_top_edge(surface, kind):
    host, actor = surface
    widget = control(host, kind=kind)
    rect = activity(widget)
    landing = choose_landing(actor, rect, protected=(rect,))
    assert landing is not None and landing.widget is widget
    assert landing.feet.y == pytest.approx(widget.y())
    assert inside(landing.feet, actor.body, actor.world.snapshot().bounds)
    assert not colliding(landing.feet, actor.body, actor.world.snapshot())
    assert not body_rect(landing.feet, actor.body).intersects(rect)
    assert is_valid_landing(actor, landing, protected=(rect,))
    assert landing_under_feet(actor, Point(landing.feet.x, landing.feet.y + .5)).widget is widget
    assert landing_under_feet(actor, Point(landing.feet.x, landing.feet.y + 3)) is None


def test_narrow_and_no_headroom_platforms_are_rejected(surface):
    host, actor = surface
    widget = control(host, width=10)
    assert choose_landing(actor, activity(widget)) is None
    widget.setGeometry(250, 20, 180, 40)
    assert choose_landing(actor, activity(widget)) is None


def test_body_clearance_and_active_content_can_remove_all_landings(surface):
    host, actor = surface
    widget = control(host)
    roof = control(host, x=230, y=190, width=220)
    # Neither an obstructed lower roof nor its protected upper blocker is usable.
    protected = Rect(0, 0, 800, 190)
    assert choose_landing(actor, activity(widget), protected=(protected,)) is None
    roof.hide()
    rect = activity(widget)
    landing = choose_landing(actor, rect)
    assert landing is not None
    footprint = body_rect(landing.feet, actor.body)
    shifted = choose_landing(actor, rect, protected=(footprint.expanded(20),))
    assert shifted is not None
    assert not body_rect(shifted.feet, actor.body).intersects(footprint.expanded(20))
    assert choose_landing(actor, rect, protected=(Rect(200, 150, 500, 250),)) is None
    assert resolve_landing(actor, landing, protected=(footprint,)) is None


@pytest.mark.parametrize("kind", [QFrame, QGroupBox])
def test_framed_blocks_are_support_without_becoming_world_solids(surface, kind):
    host, actor = surface
    block = kind(host)
    if isinstance(block, QFrame):
        block.setFrameShape(QFrame.Shape.StyledPanel)
    else:
        block.setTitle("Grouped controls")
    block.setGeometry(200, 300, 350, 200)
    block.show()
    assert actor.world.snapshot().obstacles == ()
    landing = choose_landing(actor, activity(block))
    assert landing is not None and landing.widget is block
    assert 300 <= landing.feet.y <= 320
    if isinstance(block, QGroupBox):
        option = QStyleOptionGroupBox()
        block.initStyleOption(option)
        title = block.style().subControlRect(QStyle.ComplexControl.CC_GroupBox,
                    option, QStyle.SubControl.SC_GroupBoxLabel, block)
        title_rect = Rect(block.x() + title.x(), block.y() + title.y(),
                    block.x() + title.x() + title.width(), block.y() + title.y() + title.height())
        assert not body_rect(landing.feet, actor.body).intersects(title_rect)
    assert actor.world.snapshot().obstacles == ()
    geometry = block.geometry()
    assert resolve_landing(actor, landing) is not None
    assert block.geometry() == geometry


def test_tracking_rechecks_headroom_and_new_obstacles(surface):
    host, actor = surface
    widget = control(host)
    landing = choose_landing(actor, activity(widget))
    widget.move(widget.x(), 30)
    assert resolve_landing(actor, landing) is None
    widget.move(widget.x(), 250)
    blocker = control(host, x=200, y=190, width=300)
    assert resolve_landing(actor, landing) is None
    blocker.hide()
    assert resolve_landing(actor, landing) is not None


def test_hidden_moved_and_deleted_supports_are_revalidated(surface):
    host, actor = surface
    widget = control(host)
    landing = choose_landing(actor, activity(widget))
    widget.move(widget.x() + 60, widget.y() + 25)
    assert not is_valid_landing(actor, landing)
    moved = resolve_landing(actor, landing)
    assert moved.feet == Point(landing.feet.x + 60, landing.feet.y + 25)
    assert is_valid_landing(actor, moved)
    widget.hide()
    assert resolve_landing(actor, moved) is None
    widget.show()
    widget.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert landing.widget is None
    assert resolve_landing(actor, landing) is None


def test_resolving_known_support_does_not_scan_root_inventory(surface, monkeypatch):
    host, actor = surface
    widget = control(host)
    landing = choose_landing(actor, activity(widget))
    assert landing is not None
    assert not actor.world.dirty

    def unexpected_scan(*args, **kwargs):
        pytest.fail("Resolving a known support must not enumerate the root subtree")

    monkeypatch.setattr(host, "findChildren", unexpected_scan)
    monkeypatch.setattr(actor.world, "snapshot", unexpected_scan)
    assert resolve_landing(actor, landing).feet == landing.feet
    assert landing_under_feet(actor, landing.feet).widget is widget
    assert choose_landing(actor, activity(widget)).widget is widget


def test_local_landing_search_ignores_far_platform_and_checks_near_headroom(surface):
    host, actor = surface
    widget = control(host, x=500, y=450)
    preferred = Rect(100, 200, 101, 201)
    region = Rect(80, 160, 180, 300)
    assert choose_landing(actor, preferred, search_region=region) is None
    widget.move(100, 250)
    landing = choose_landing(actor, preferred, search_region=region)
    assert landing is not None and landing.widget is widget
    assert region.contains(landing.feet)
    roof = control(host, x=80, y=190, width=200)
    assert resolve_landing(actor, landing) is None
    roof.hide()
    assert resolve_landing(actor, landing).widget is widget


def test_cached_support_avoids_repeated_visible_regions_and_ignores_far_motion(surface, monkeypatch):
    host, actor = surface
    widget = control(host)
    far = control(host, x=650, y=500, width=100)
    landing = choose_landing(actor, activity(widget))
    assert resolve_landing(actor, landing) is not None

    def unexpected_exposure():
        pytest.fail("Stable support must reuse its validated exposed edge")

    monkeypatch.setattr(widget, "visibleRegion", unexpected_exposure)
    for _ in range(10):
        assert resolve_landing(actor, landing).feet == landing.feet
    far.move(660, 500)
    assert resolve_landing(actor, landing).feet == landing.feet


def test_cached_support_rechecks_silent_mask_changes_and_front_sibling_order(surface):
    host, actor = surface
    widget = control(host)
    cover = QWidget(host)
    cover.setGeometry(250, 240, 180, 30)
    cover.show()
    cover.lower()
    landing = choose_landing(actor, activity(widget))
    assert landing is not None
    assert resolve_landing(actor, landing) is not None
    cover.raise_()
    assert resolve_landing(actor, landing) is None
    cover.lower()
    assert resolve_landing(actor, landing) is not None
    widget.setMask(QRegion(QRect(0, 10, widget.width(), 30)))
    assert resolve_landing(actor, landing) is None
    widget.clearMask()
    assert resolve_landing(actor, landing) is not None


def test_cached_support_detects_neighbour_mask_exposing_a_top(surface):
    host, actor = surface
    widget = control(host)
    cover = QWidget(host)
    cover.setGeometry(widget.geometry())
    cover.setMask(QRegion(QRect(0, 10, cover.width(), 30)))
    cover.show()
    cover.raise_()
    landing = choose_landing(actor, activity(widget))
    assert landing is not None
    assert resolve_landing(actor, landing) is not None
    cover.clearMask()
    assert resolve_landing(actor, landing) is None


def test_cached_support_rejects_a_silently_removed_frame(surface):
    host, actor = surface
    frame = QFrame(host)
    frame.setGeometry(200, 300, 350, 200)
    frame.setFrameShape(QFrame.Shape.StyledPanel)
    frame.show()
    landing = choose_landing(actor, activity(frame))
    assert resolve_landing(actor, landing) is not None
    frame.setFrameShape(QFrame.Shape.NoFrame)
    assert resolve_landing(actor, landing) is None


def test_cached_nested_support_rechecks_masks_above_world_root(qtbot):
    window = QWidget()
    window.resize(900, 700)
    qtbot.addWidget(window)
    pane = QWidget(window)
    pane.setGeometry(30, 100, 450, 450)
    button = control(pane, x=100, y=220, width=220)
    actor = RobotActor(pane)
    actor.timer.stop()
    window.show()
    actor.show()
    qtbot.waitExposed(window)
    try:
        landing = choose_landing(actor, Rect(100, 220, 320, 260))
        assert resolve_landing(actor, landing) is not None
        window.setMask(QRegion(QRect(0, 0, 900, 200)))
        assert resolve_landing(actor, landing) is None
        window.clearMask()
        assert resolve_landing(actor, landing) is not None
    finally:
        actor.stop()


def test_reparented_support_is_rejected_before_coordinate_mapping(surface, qtbot, monkeypatch):
    host, actor = surface
    widget = control(host)
    landing = choose_landing(actor, activity(widget))
    other_window = QWidget()
    qtbot.addWidget(other_window)
    widget.setParent(other_window)

    def unexpected_mapping():
        pytest.fail("A foreign support must be rejected before scene mapping")

    # The overlay independently maps its damage during queued scene updates.
    # Only the resolver call is forbidden from mapping this foreign support.
    with monkeypatch.context() as patch:
        patch.setattr(actor.world, "_coordinates", unexpected_mapping)
        assert resolve_landing(actor, landing) is None


def test_scroll_tracking_rejects_a_clipped_real_top(surface):
    host, actor = surface
    scroll = QScrollArea(host)
    scroll.setFrameShape(QFrame.Shape.NoFrame)
    scroll.setGeometry(100, 80, 400, 400)
    content = QWidget()
    content.resize(380, 900)
    widget = control(content, x=80, y=300)
    scroll.setWidget(content)
    scroll.show()
    rect = Rect(180, 380, 360, 420)
    landing = choose_landing(actor, rect)
    assert landing is not None and landing.widget is widget
    scroll.verticalScrollBar().setValue(30)
    moved = resolve_landing(actor, landing)
    assert moved is not None
    assert moved.feet.y == pytest.approx(landing.feet.y - 30)
    scroll.verticalScrollBar().setValue(320)
    assert resolve_landing(actor, landing) is None
    assert landing_under_feet(actor, Point(landing.feet.x, 80)) is None


def test_top_clipping_does_not_create_a_fake_ancestor_edge(surface):
    host, actor = surface
    container = QWidget(host)
    container.setGeometry(100, 200, 400, 200)
    container.show()
    widget = control(container, x=80, y=-15)
    assert actor.world.snapshot().obstacles
    assert choose_landing(actor, Rect(180, 200, 360, 230)) is None


def test_sibling_occlusion_holes_do_not_support_feet(surface):
    host, actor = surface
    widget = control(host, width=70)
    cover = QWidget(host)
    cover.setGeometry(260, 240, 50, 30)
    cover.show()
    cover.raise_()
    assert choose_landing(actor, activity(widget)) is None
    cover.hide()
    assert choose_landing(actor, activity(widget)) is not None


def test_axis_aligned_mapping_tracks_scale_but_rejects_rotation(surface):
    host, actor = surface
    widget = control(host)
    landing = choose_landing(actor, activity(widget))
    assert landing is not None
    actor.setTransform(QTransform().scale(2, 2))
    scaled = resolve_landing(actor, landing)
    assert scaled is not None
    assert scaled.feet.y == pytest.approx(landing.feet.y / 2)
    assert scaled.feet.x == pytest.approx(landing.feet.x / 2)
    actor.rotate(5)
    assert resolve_landing(actor, landing) is None
    assert choose_landing(actor, activity(widget)) is None


@pytest.mark.parametrize("transform", [QTransform().scale(0, 0),
        QTransform().scale(-1, 1), QTransform().shear(.2, 0)])
def test_unsupported_view_mappings_never_create_platforms(surface, transform):
    host, actor = surface
    widget = control(host)
    actor.setTransform(transform)
    assert choose_landing(actor, activity(widget)) is None


def test_unframed_and_transparent_actor_surfaces_are_not_candidates(surface):
    host, actor = surface
    frame = QFrame(host)
    frame.setGeometry(100, 200, 400, 300)
    frame.setFrameShape(QFrame.Shape.NoFrame)
    frame.show()
    actor.raise_()
    assert choose_landing(actor, activity(frame)) is None
    widget = control(host)
    actor.raise_()
    assert choose_landing(actor, activity(widget)).widget is widget


def test_nested_world_root_does_not_map_foreign_sibling_panes(qtbot):
    window = QWidget()
    window.resize(900, 700)
    qtbot.addWidget(window)
    pane = QWidget(window)
    pane.setGeometry(30, 100, 450, 450)
    foreign = QScrollArea(window)
    foreign.setGeometry(500, 100, 350, 450)
    foreign.setWidget(QWidget())
    button = control(pane, x=100, y=220, width=220)
    actor = RobotActor(pane)
    actor.timer.stop()
    window.show()
    actor.show()
    qtbot.waitExposed(window)
    try:
        landing = choose_landing(actor, Rect(100, 220, 320, 260))
        assert landing is not None and landing.widget is button
        assert resolve_landing(actor, landing) is not None
        actor.place(QPointF(landing.feet.x, landing.feet.y - actor.FOOT_Y * actor.character_scale))
        actor.advance_frame(.05)
        assert actor.support.landing.widget is button
    finally:
        actor.stop()


def test_nonoverlay_viewport_root_with_sibling_panes_has_no_foreign_support(qtbot):
    window = QWidget()
    window.resize(900, 700)
    qtbot.addWidget(window)
    actor = RobotActor(window, overlay=False)
    actor.setGeometry(30, 100, 450, 450)
    actor.timer.stop()
    foreign = QScrollArea(window)
    foreign.setGeometry(500, 100, 350, 450)
    control(foreign.viewport(), x=40, y=180)
    window.show()
    actor.show()
    qtbot.waitExposed(window)
    try:
        assert choose_landing(actor, Rect(100, 200, 300, 250)) is None
        actor.advance_frame(.05)
        assert actor.support.landing is None
    finally:
        actor.stop()


def test_only_explicitly_registered_surface_overlays_do_not_occlude_support(surface):
    host, actor = surface
    button = control(host)
    overlay = QWidget(host)
    overlay.setGeometry(host.rect())
    overlay.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    overlay.show()
    overlay.raise_()
    assert choose_landing(actor, activity(button)) is None
    overlay.setProperty("robotSurfaceOverlay", True)
    landing = choose_landing(actor, activity(button))
    assert landing is not None and landing.widget is button
    assert resolve_landing(actor, landing) is not None
    overlay.setProperty("robotSurfaceOverlay", False)
    assert resolve_landing(actor, landing) is None
