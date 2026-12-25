"""Widget solids and visible scene bounds share the WidgetTarget coordinate map."""
import pytest

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt
from PySide6.QtGui import QTransform
from PySide6.QtWidgets import QApplication, QFrame, QGraphicsScene, QGraphicsView, QPushButton, QWidget

from screph_character.presentation.targets import WidgetTarget
from screph_character.robot_interactions.geometry import Rect
from screph_character.robot_interactions.widgets import WidgetWorld


@pytest.fixture
def surface(qtbot):
    host = QWidget()
    host.resize(600, 400)
    qtbot.addWidget(host)
    view = QGraphicsView(host)
    view.setFrameShape(QFrame.Shape.NoFrame)
    view.setGeometry(40, 30, 400, 300)
    view.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    view.setScene(QGraphicsScene(view))
    view.setSceneRect(-200, -100, 1000, 800)
    view.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
    source = QPushButton("Target", host)
    source.setGeometry(160, 120, 100, 40)
    host.show()
    qtbot.waitExposed(host)
    world = WidgetWorld(host, view, host)
    target = WidgetTarget(source, view, capture_required=False)
    yield host, view, source, world, target
    target.close()
    world.close()


def assert_matches(actual, expected):
    assert actual.left == pytest.approx(expected.left())
    assert actual.top == pytest.approx(expected.top())
    assert actual.right == pytest.approx(expected.right())
    assert actual.bottom == pytest.approx(expected.bottom())


@pytest.mark.parametrize("scale", [1., 2., .5])
def test_world_solids_match_target_scene_coordinates(surface, scale):
    host, view, source, world, target = surface
    view.setTransform(QTransform().translate(17, -9).scale(scale, scale))
    snapshot = world.snapshot()
    assert len(snapshot.obstacles) == 1
    assert_matches(snapshot.obstacles[0].rect, target.scene_rect())
    assert snapshot.bounds.width == pytest.approx(view.viewport().width() / scale)
    assert snapshot.bounds.height == pytest.approx(view.viewport().height() / scale)
    assert source.geometry().x() == 160  # Geometry observation never moves UI.


def test_transform_and_scroll_refresh_clean_cache_without_widget_events(surface):
    host, view, source, world, target = surface
    initial = world.snapshot()
    assert not world.dirty
    view.scale(2, 2)
    world.dirty = False  # The view itself is ignored by the event inventory.
    scaled = world.snapshot()
    assert scaled.revision > initial.revision
    assert scaled.bounds.width == pytest.approx(initial.bounds.width / 2)
    assert_matches(scaled.obstacles[0].rect, target.scene_rect())
    view.horizontalScrollBar().setValue(view.horizontalScrollBar().value() + 25)
    world.dirty = False
    scrolled = world.snapshot()
    assert scrolled.revision > scaled.revision
    assert_matches(scrolled.obstacles[0].rect, target.scene_rect())
    assert world.snapshot() is scrolled


def test_viewport_bounds_clip_obstacles_and_ignore_larger_scene_rect(surface):
    host, view, source, world, target = surface
    view.scale(2, 2)
    source.setGeometry(420, 120, 100, 40)
    snapshot = world.snapshot()
    assert snapshot.bounds.width < view.sceneRect().width()
    assert len(snapshot.obstacles) == 1
    solid = snapshot.obstacles[0].rect
    assert solid.right == pytest.approx(snapshot.bounds.right)
    assert 0 < solid.width < source.width() / 2
    source.move(500, 120)
    assert not world.snapshot().obstacles


def test_bounds_clip_viewport_by_host_ancestor(surface):
    host, view, source, world, target = surface
    view.setGeometry(-40, -30, 400, 300)
    view.scale(2, 2)
    snapshot = world.snapshot()
    origin = view.viewport().mapFromGlobal(host.mapToGlobal(QPoint()))
    inverse, _ = view.viewportTransform().inverted()
    expected_top_left = inverse.map(QPointF(origin))
    assert snapshot.bounds.left == pytest.approx(expected_top_left.x())
    assert snapshot.bounds.top == pytest.approx(expected_top_left.y())
    assert snapshot.bounds.width == pytest.approx((view.viewport().width() - 40) / 2)
    assert snapshot.bounds.height == pytest.approx((view.viewport().height() - 30) / 2)


def test_generic_ignored_widget_retains_root_pixel_contract(qtbot):
    host = QWidget()
    host.resize(500, 300)
    qtbot.addWidget(host)
    source = QPushButton("Obstacle", host)
    source.setGeometry(80, 90, 100, 30)
    ignored = QWidget(host)
    ignored.setGeometry(250, 80, 80, 80)
    host.show()
    qtbot.waitExposed(host)
    world = WidgetWorld(host, ignored, host)
    try:
        snapshot = world.snapshot()
        assert snapshot.bounds == Rect(0, 0, 500, 300)
        assert snapshot.obstacles[0].rect == Rect(80, 90, 180, 120)
    finally:
        world.close()


def test_singular_view_transform_has_no_traversable_world(surface):
    host, view, source, world, target = surface
    view.setTransform(QTransform().scale(0, 0))
    snapshot = world.snapshot()
    assert snapshot.bounds.width == snapshot.bounds.height == 0
    assert snapshot.obstacles == ()


def test_rotated_view_uses_four_corner_obstacle_aabb(surface):
    host, view, source, world, target = surface
    view.rotate(12)
    snapshot = world.snapshot()
    assert_matches(snapshot.obstacles[0].rect, target.scene_rect())
    assert snapshot.obstacles[0].rect.width > source.width()
def _root_region(world, rect):
    _, inverse, offset, _ = world._coordinates()
    return world._scene_rect(QRectF(rect.left, rect.top, rect.width, rect.height), inverse, offset)


def test_local_snapshot_preserves_bounds_and_transform_mapping(surface):
    host, view, source, world, target = surface
    view.scale(2, 2)
    full = world.snapshot()
    nearby = world.snapshot_near(full.obstacles[0].rect.expanded(1))
    assert nearby.bounds == full.bounds
    assert nearby.obstacles == full.obstacles
    assert source in world.widgets_near(nearby.obstacles[0].rect)
    view.horizontalScrollBar().setValue(view.horizontalScrollBar().value() + 17)
    rect = target.scene_rect()
    region = Rect(rect.left(), rect.top(), rect.right(), rect.bottom())
    assert_matches(world.snapshot_near(region).obstacles[0].rect, rect)


def test_local_queries_do_not_inventory_or_measure_distant_widgets(surface, monkeypatch):
    host, view, source, world, target = surface
    distant = QPushButton("Far", host)
    distant.setGeometry(330, 260, 90, 35)
    distant.show()
    world.snapshot()
    original = world._measure
    measured = []
    def measure(widget):
        measured.append(widget)
        return original(widget)
    monkeypatch.setattr(world, "_measure", measure)
    def no_inventory(*args, **kwargs):
        pytest.fail("Local query rescanned the whole QWidget tree")
    monkeypatch.setattr(host, "findChildren", no_inventory)
    region = _root_region(world, Rect(160, 120, 260, 160))
    for _ in range(5):
        world.snapshot_near(region)
        world.widgets_near(region)
    assert measured == []
    distant.move(340, 260)
    world.snapshot_near(region)
    assert measured == []  # Moving a remote node updates only its local entry.
    measured.clear()
    world.snapshot_near(region)
    assert measured == []
    view.scale(2, 2)
    world.snapshot_near(_root_region(world, Rect(160, 120, 260, 160)))
    assert measured == []


def test_cold_local_query_skips_hidden_and_distant_subtrees(qtbot, monkeypatch):
    host = QWidget()
    host.resize(600, 400)
    qtbot.addWidget(host)
    nearby = QPushButton("Visible", host)
    nearby.setGeometry(40, 50, 100, 40)
    distant = QWidget(host)
    distant.setGeometry(800, 0, 400, 400)
    distant_children = [QPushButton("Far", distant) for _ in range(200)]
    for child in distant_children:
        child.setGeometry(40, 50, 100, 40)
    hidden = QWidget(host)
    hidden.setGeometry(0, 0, 400, 400)
    hidden_children = [QPushButton("Hidden", hidden) for _ in range(200)]
    ignored = QWidget(host)
    host.show()
    hidden.hide()
    qtbot.waitExposed(host)
    world = WidgetWorld(host, ignored, host)
    try:
        monkeypatch.setattr(host, "findChildren", lambda *_: pytest.fail("Cold query inventoried the whole host"))
        initial = world.snapshot_near(Rect(30, 40, 150, 100))
        assert len(initial.obstacles) == 1
        assert world.widget_for(initial.obstacles[0].key) is nearby
        assert not any(id(child) in world._nodes for child in distant_children + hidden_children)
        distant.move(0, 0)
        revealed = world.snapshot_near(Rect(30, 40, 150, 100))
        assert len(revealed.obstacles) == 201
        assert all(id(child) in world._nodes for child in distant_children)
        assert not any(id(child) in world._nodes for child in hidden_children)
        hidden.show()
        hidden_children[0].setGeometry(200, 200, 70, 30)
        full = world.snapshot()
        assert any(world.widget_for(item.key) is hidden_children[0] for item in full.obstacles)
    finally:
        world.close()


def test_new_distant_branch_does_not_remeasure_existing_controls(surface, monkeypatch):
    host, view, source, world, target = surface
    world.snapshot()
    original = world._measure
    measured = []

    def measure(widget):
        measured.append(widget)
        return original(widget)

    monkeypatch.setattr(world, "_measure", measure)
    distant = QPushButton("New", host)
    distant.setGeometry(330, 260, 90, 35)
    distant.show()
    world.snapshot_near(_root_region(world, Rect(160, 120, 260, 160)))
    assert measured == []  # New remote geometry stays lazy until queried.


def test_deferred_new_branch_discovers_only_observed_parents(surface, qtbot):
    host, view, source, world, target = surface
    world.snapshot()
    distant = QWidget(host)
    distant.setGeometry(1500, 1500, 100, 12000)
    rows, buttons = [], []
    for index in range(200):
        row = QWidget(distant)
        row.setGeometry(0, index * 60, 80, 50)
        button = QPushButton("Nested", row)
        button.setGeometry(5, 5, 50, 25)
        rows.append(row)
        buttons.append(button)
    distant.show()
    qtbot.waitUntil(lambda: not world._new_parents)
    assert id(distant) in world._nodes
    assert not any(id(widget) in world._nodes for widget in rows + buttons)
    distant.move(20, 20)
    visible = world.snapshot_near(_root_region(world, Rect(20, 20, 100, 100)))
    assert all(id(widget) in world._nodes for widget in rows)
    assert id(buttons[0]) in world._nodes
    assert id(buttons[-1]) not in world._nodes
    assert any(world.widget_for(item.key) is buttons[0] for item in visible.obstacles)


def test_widget_moving_into_stationary_query_is_detected(surface):
    host, view, source, world, target = surface
    region = _root_region(world, Rect(170, 130, 200, 150))
    source.move(330, 240)
    assert not world.snapshot_near(region).obstacles
    source.move(160, 120)
    result = world.snapshot_near(region)
    assert len(result.obstacles) == 1
    assert world.widget_for(result.obstacles[0].key) is source
    source.hide()
    assert not world.snapshot_near(region).obstacles
    assert source not in world.widgets_near(region)
    source.show()
    assert len(world.snapshot_near(region).obstacles) == 1


def test_moved_ancestor_updates_descendants_and_clips_local_geometry(surface):
    host, view, source, world, target = surface
    source.hide()
    container = QWidget(host)
    container.setGeometry(300, 180, 120, 60)
    child = QPushButton("Nested", container)
    child.setGeometry(70, 20, 100, 30)
    container.show()
    region = _root_region(world, Rect(160, 120, 280, 180))
    assert not world.snapshot_near(region).obstacles
    container.move(160, 120)
    nearby = world.snapshot_near(region)
    assert nearby.obstacles[0].rect == _root_region(world, Rect(230, 140, 280, 170))
    container.hide()
    assert not world.snapshot_near(region).obstacles
    container.show()
    assert len(world.snapshot_near(region).obstacles) == 1


def test_removed_and_deleted_widgets_leave_no_local_solids(surface, qtbot):
    from PySide6.QtCore import QCoreApplication, QEvent
    from shiboken6 import isValid
    host, view, source, world, target = surface
    region = _root_region(world, Rect(150, 110, 270, 170))
    initial = world.snapshot_near(region)
    key = initial.obstacles[0].key
    source.setParent(None)
    assert not world.snapshot_near(region).obstacles
    assert world.widget_for(key) is None
    source.setParent(host)
    source.setGeometry(160, 120, 100, 40)
    source.show()
    assert len(world.snapshot_near(region).obstacles) == 1
    source.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert not isValid(source)
    assert not world.snapshot_near(region).obstacles
    assert world.widgets_near(region) == ()
    assert world.widget_for(key) is None


def test_support_frames_are_local_candidates_without_solid_interiors(surface):
    from PySide6.QtWidgets import QGroupBox
    host, view, source, world, target = surface
    source.hide()
    frame = QFrame(host)
    frame.setFrameShape(QFrame.Shape.Box)
    frame.setGeometry(130, 100, 170, 80)
    group = QGroupBox("Group", host)
    group.setGeometry(320, 200, 100, 80)
    frame.show()
    group.show()
    region = _root_region(world, Rect(140, 90, 280, 120))
    assert frame in world.widgets_near(region)
    assert group not in world.widgets_near(region)
    assert not world.snapshot_near(region).obstacles
    frame.move(330, 220)
    group.move(140, 100)
    assert frame not in world.widgets_near(region)
    assert group in world.widgets_near(region)


def test_full_snapshot_still_contains_distant_obstacles_after_local_refresh(surface):
    host, view, source, world, target = surface
    distant = QPushButton("Far", host)
    distant.setGeometry(340, 260, 90, 35)
    distant.show()
    local = world.snapshot_near(_root_region(world, Rect(160, 120, 260, 160)))
    assert len(local.obstacles) == 1
    assert len(world.snapshot().obstacles) == 2
    distant.move(320, 250)
    assert len(world.snapshot_near(_root_region(world, Rect(160, 120, 260, 160))).obstacles) == 1
    assert any(item.rect.left == _root_region(world, Rect(320, 250, 410, 285)).left for item in world.snapshot().obstacles)


def test_explicit_obstacle_ancestor_owns_newly_attached_children(surface):
    host, view, source, world, target = surface
    source.hide()
    container = QWidget(host)
    container.setGeometry(160, 120, 110, 65)
    container.setProperty("robotObstacle", True)
    container.show()
    world.snapshot_near(_root_region(world, Rect(150, 110, 280, 190)))
    child = QPushButton("Child", container)
    child.setGeometry(10, 10, 80, 30)
    child.show()
    nearby = world.snapshot_near(_root_region(world, Rect(150, 110, 280, 190)))
    assert len(nearby.obstacles) == 1
    assert world.widget_for(nearby.obstacles[0].key) is container
    container.setProperty("robotObstacle", False)
    nearby = world.snapshot_near(_root_region(world, Rect(150, 110, 280, 190)))
    assert len(nearby.obstacles) == 1
    assert world.widget_for(nearby.obstacles[0].key) is child


def test_scrollbar_thumb_updates_locally_from_value_and_range_signals(surface):
    from PySide6.QtWidgets import QScrollBar
    host, view, source, world, target = surface
    source.hide()
    bar = QScrollBar(Qt.Orientation.Vertical, host)
    bar.setGeometry(300, 70, 20, 200)
    bar.setRange(0, 100)
    bar.setPageStep(20)
    bar.show()
    region = _root_region(world, Rect(290, 60, 330, 280))
    initial = world.snapshot_near(region)
    assert len(initial.obstacles) == 1
    assert initial.obstacles[0].rect.height < bar.height()
    bar.setValue(80)
    moved = world.snapshot_near(region)
    assert moved.obstacles[0].rect.top > initial.obstacles[0].rect.top
    bar.setRange(0, 0)
    assert not world.snapshot_near(region).obstacles


@pytest.mark.parametrize("editor_class", ["QTextEdit", "QPlainTextEdit"])
def test_read_only_toggle_refreshes_cached_solidity(surface, editor_class):
    from PySide6 import QtWidgets
    host, view, source, world, target = surface
    source.hide()
    editor = getattr(QtWidgets, editor_class)(host)
    editor.setGeometry(130, 100, 160, 80)
    editor.show()
    region = _root_region(world, Rect(140, 110, 260, 160))
    key = world._key(editor)
    assert any(item.key == key for item in world.snapshot_near(region).obstacles)
    editor.setReadOnly(True)
    assert all(item.key != key for item in world.snapshot_near(region).obstacles)
    assert editor in world.widgets_near(region)  # It is still a decorative surface.
    editor.setReadOnly(False)
    assert any(item.key == key for item in world.snapshot_near(region).obstacles)


def test_page_step_refreshes_only_nearby_scrollbars_and_explicit_full_snapshot(surface, monkeypatch):
    from PySide6.QtWidgets import QScrollBar
    host, view, source, world, target = surface
    source.hide()
    bars = []
    for x in (140, 350):
        bar = QScrollBar(Qt.Orientation.Vertical, host)
        bar.setGeometry(x, 70, 20, 200)
        bar.setRange(0, 100)
        bar.setValue(40)
        bar.setPageStep(10)
        bar.show()
        bars.append(bar)
    region = _root_region(world, Rect(130, 60, 170, 280))
    full = world.snapshot()
    key = world._key(bars[0])
    initial = next(item.rect for item in full.obstacles if item.key == key)
    probed = []
    original = world._scrollbar_state

    def probe(widget):
        probed.append(widget)
        return original(widget)

    monkeypatch.setattr(world, "_scrollbar_state", probe)
    bars[0].setPageStep(90)
    updated = world.snapshot_near(region).obstacles[0].rect
    assert updated.height > initial.height
    assert bars[0].value() == 40 and (bars[0].minimum(), bars[0].maximum()) == (0, 100)
    assert bars[1] not in probed
    bars[0].setPageStep(20)
    explicit = next(item.rect for item in world.snapshot().obstacles if item.key == key)
    assert explicit.height < updated.height
    assert explicit.height > initial.height


def test_clean_queries_and_root_layout_request_do_not_walk_geometry_chains(surface, monkeypatch):
    from PySide6.QtCore import QEvent
    host, view, source, world, target = surface
    region = _root_region(world, Rect(150, 110, 280, 180))
    world.snapshot_near(region)

    def unexpected(*args, **kwargs):
        pytest.fail("An unchanged local query walked the geometry chain")

    monkeypatch.setattr(world, "_uncached_visible_rect", unexpected)
    monkeypatch.setattr(world, "_measure", unexpected)
    QApplication.sendEvent(host, QEvent(QEvent.Type.LayoutRequest))
    for _ in range(10):
        assert world.snapshot_near(region).obstacles
        assert source in world.widgets_near(region)
        world.geometry_stamp(region)


def test_local_occluder_query_and_stamp_follow_stacking_without_far_invalidations(surface):
    host, view, source, world, target = surface
    front = QWidget(host)
    front.setGeometry(170, 115, 50, 35)
    far = QWidget(host)
    far.setGeometry(340, 240, 50, 30)
    front.show()
    far.show()
    region = _root_region(world, Rect(160, 110, 270, 170))
    root_rect = QRectF(160, 110, 110, 60)
    assert front in world.children_near(host, root_rect, above=source)
    before = world.geometry_stamp(region)
    far.move(350, 240)
    assert world.geometry_stamp(region) == before
    front.lower()
    assert world.geometry_stamp(region) != before
    assert front not in world.children_near(host, root_rect, above=source)
    front.raise_()
    assert front in world.children_near(host, root_rect, above=source)
    front.hide()
    assert front not in world.children_near(host, root_rect)


def test_silent_local_mask_change_updates_solids_and_local_stamp(surface):
    from PySide6.QtGui import QRegion
    from PySide6.QtCore import QRect
    host, view, source, world, target = surface
    region = _root_region(world, Rect(150, 110, 280, 180))
    before = world.geometry_stamp(region)
    original = world.snapshot_near(region).obstacles[0].rect
    source.setMask(QRegion(QRect(0, 0, 30, 40)))
    after = world.geometry_stamp(region)
    masked = world.snapshot_near(region).obstacles[0].rect
    assert after != before
    assert masked.width == 30 and masked.width < original.width
    source.clearMask()
    assert world.snapshot_near(region).obstacles[0].rect == original


def test_subhost_external_ancestor_resize_refreshes_viewport_and_control_clip(qtbot):
    window = QWidget()
    window.resize(500, 400)
    qtbot.addWidget(window)
    root = QWidget(window)
    root.setGeometry(30, 40, 400, 300)
    view = QGraphicsView(root)
    view.setFrameShape(QFrame.Shape.NoFrame)
    view.setGeometry(root.rect())
    view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    view.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    view.setScene(QGraphicsScene(view))
    view.setSceneRect(0, 0, 400, 300)
    view.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
    source = QPushButton("Clipped", root)
    source.setGeometry(250, 220, 100, 50)
    window.show()
    qtbot.waitExposed(window)
    world = WidgetWorld(root, view, root)
    region = Rect(240, 210, 370, 290)
    try:
        initial = world.snapshot_near(region)
        window.resize(500, 280)
        clipped = world.snapshot_near(region)
        assert clipped.bounds.bottom == 240
        assert clipped.obstacles[0].rect.bottom == 240
        assert clipped.obstacles[0].rect.height < initial.obstacles[0].rect.height
        window.resize(500, 400)
        assert world.snapshot_near(region).obstacles == initial.obstacles
    finally:
        world.close()


@pytest.mark.parametrize("control_class", ["QCheckBox", "QRadioButton"])
def test_label_size_hint_refreshes_without_changing_control_geometry(surface, control_class):
    from PySide6 import QtWidgets
    host, view, source, world, target = surface
    source.hide()
    control = getattr(QtWidgets, control_class)("x", host)
    control.setGeometry(130, 100, 250, 40)
    control.show()
    region = _root_region(world, Rect(120, 90, 390, 150))
    original_geometry = control.geometry()
    initial = world.snapshot_near(region).obstacles[0].rect
    control.setText("A longer checkbox label")
    changed = world.snapshot_near(region).obstacles[0].rect
    assert control.geometry() == original_geometry
    assert changed.width > initial.width


def test_child_added_does_not_wrap_unfinished_numeric_line_edit_as_qwidget(surface, qtbot):
    from PySide6.QtWidgets import QLineEdit
    from screen_selector.cv.methods.core.schema import ParamDef
    from screen_selector.shared.widgets.scrub_spinbox import NumericParamControl
    host, view, source, world, target = surface
    world.snapshot()
    param = ParamDef("radius", "Radius", "int", 12, min_value=0, max_value=100, step=1)
    control = NumericParamControl(param, 12, host)
    editor = control._spin.lineEdit()
    assert isinstance(editor, QLineEdit)
    assert editor.metaObject().className() == "QLineEdit"
    assert editor.textMargins() is not None
    control.setGeometry(140, 100, 200, 36)
    control.show()
    QApplication.processEvents()
    assert isinstance(control._spin.lineEdit(), QLineEdit)
    assert not host.grab().isNull()


def test_close_cancels_deferred_branch_discovery(surface, monkeypatch):
    host, view, source, world, target = surface
    world.snapshot()
    child = QWidget(host)
    assert world._discovery_timer.isActive()
    world.close()

    def unexpected(*args, **kwargs):
        pytest.fail("Closed inventory attempted deferred widget discovery")

    monkeypatch.setattr(host, "children", unexpected)
    QApplication.processEvents()
    assert not world._discovery_timer.isActive()
    assert not world._new_parents


def test_scroll_container_move_updates_only_local_branches(qtbot, monkeypatch):
    from PySide6.QtWidgets import QScrollArea
    host = QWidget()
    host.resize(500, 330)
    qtbot.addWidget(host)
    scroll = QScrollArea(host)
    scroll.setGeometry(0, 0, 360, 300)
    content = QWidget()
    content.resize(330, 4000)
    controls = []
    for section in range(40):
        group = QWidget(content)
        group.setGeometry(0, section * 100, 320, 100)
        for column in range(5):
            control = QPushButton(str(section), group)
            control.setGeometry(column * 60, 10, 55, 30)
            controls.append(control)
    scroll.setWidget(content)
    ignored = QWidget(host)
    ignored.hide()
    host.show()
    qtbot.waitExposed(host)
    world = WidgetWorld(host, ignored, host)
    region = Rect(5, 5, 120, 80)
    try:
        initial = world.snapshot_near(region)
        initial_stamp = world.geometry_stamp(region)
        measured, synced, traversed = [], [], []
        original_measure, original_sync, original_subtree = world._measure, world._sync_node, world._subtree

        def measure(widget):
            measured.append(widget)
            return original_measure(widget)

        def sync(identity):
            synced.append(identity)
            return original_sync(identity)

        def subtree(identity):
            traversed.append(identity)
            return original_subtree(identity)

        monkeypatch.setattr(world, "_measure", measure)
        monkeypatch.setattr(world, "_sync_node", sync)
        monkeypatch.setattr(world, "_subtree", subtree)
        scroll.verticalScrollBar().setValue(2400)
        current = world.snapshot_near(region)
        assert initial.obstacles != current.obstacles
        assert any(item.key == world._key(controls[24 * 5]) for item in current.obstacles)
        assert world.geometry_stamp(region) != initial_stamp
        assert traversed == []
        assert id(content) in synced and len(synced) < 8
        assert len(measured) < 12
        assert controls[10 * 5] not in measured  # An offscreen intermediate branch.
        assert controls[-1] not in measured
        measured.clear()
        current_stamp = world.geometry_stamp(region)
        scroll.verticalScrollBar().setValue(2401)
        world.snapshot_near(region)
        assert world.geometry_stamp(region) != current_stamp
        assert len(measured) < 12 and traversed == []
        # An explicit full snapshot observes all currently visible controls.
        assert len(world.snapshot().obstacles) > len(current.obstacles)
    finally:
        world.close()


def test_silent_ancestor_mask_expansion_reveals_indexed_children(surface):
    from PySide6.QtCore import QRect
    from PySide6.QtGui import QRegion
    host, view, source, world, target = surface
    source.hide()
    container = QWidget(host)
    container.setGeometry(130, 100, 220, 100)
    child = QPushButton("Clipped", container)
    child.setGeometry(130, 10, 80, 30)
    container.setMask(QRegion(QRect(0, 0, 80, 100)))
    container.show()
    region = _root_region(world, Rect(260, 100, 345, 150))
    before = world.geometry_stamp(region)
    assert not world.snapshot_near(region).obstacles
    container.clearMask()
    assert world.geometry_stamp(region) != before
    assert world.snapshot_near(region).obstacles[0].key == world._key(child)
    container.setMask(QRegion(QRect(0, 0, 160, 100)))
    clipped = world.snapshot_near(region).obstacles[0].rect
    assert clipped.right == _root_region(world, Rect(260, 110, 290, 140)).right
    assert child in world.children_near(container, QRectF(260, 100, 85, 50))


def test_subhost_external_silent_mask_clips_descendants_without_changing_viewport(qtbot):
    from PySide6.QtCore import QRect
    from PySide6.QtGui import QRegion
    window = QWidget()
    window.resize(500, 400)
    qtbot.addWidget(window)
    root = QWidget(window)
    root.setGeometry(30, 40, 400, 300)
    ignored = QWidget(root)
    ignored.hide()
    child = QPushButton("External mask", root)
    child.setGeometry(200, 100, 100, 30)
    window.show()
    qtbot.waitExposed(window)
    world = WidgetWorld(root, ignored, root)
    region = Rect(190, 90, 320, 150)
    try:
        initial = world.snapshot_near(region)
        window.setMask(QRegion(QRect(0, 0, 260, 400)))
        current = world.snapshot_near(region)
        assert current.bounds == initial.bounds
        assert current.obstacles[0].rect == Rect(200, 100, 230, 130)
        window.clearMask()
        assert world.snapshot_near(region).obstacles == initial.obstacles
    finally:
        world.close()


def test_owned_window_is_excluded_from_root_inventory_after_host_move(surface, qtbot):
    host, view, source, world, target = surface
    source.hide()
    popup = QFrame(host, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint)
    qtbot.addWidget(popup)
    popup.resize(120, 60)
    popup.move(host.mapToGlobal(QPoint(180, 140)))
    control = QPushButton("Popup", popup)
    control.setGeometry(10, 10, 80, 30)
    popup.show()
    qtbot.waitExposed(popup)
    QApplication.processEvents()

    region = _root_region(world, Rect(170, 130, 310, 210))
    assert popup.parentWidget() is host
    assert not world._belongs(popup) and not world._belongs(control)
    assert not world.snapshot_near(region).obstacles
    assert popup not in world.children_near(host, QRectF(170, 130, 140, 80))
    host.move(host.pos() + QPoint(20, 10))
    assert not world.snapshot().obstacles
    assert not world.snapshot_near(region).obstacles
    popup.hide()
    assert not world.snapshot_near(region).obstacles
