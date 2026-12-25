"""Read-only incremental host inventory, queried in graphics scene coordinates.

Each parent's children are indexed in that parent's pixels. Moving a container
leaves its descendants' entries untouched; a local scene query visits only
intersecting branches. Full snapshots remain available for whole-window decisions.
Rotation/shear use conservative four-corner AABBs, not exact viewport containment.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
from weakref import ref, WeakSet, WeakValueDictionary

from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QRect, QRectF, QTimer, Slot
from PySide6.QtWidgets import (QAbstractButton, QAbstractSlider, QAbstractSpinBox,
                               QApplication, QCheckBox, QComboBox, QFrame, QGraphicsView,
                               QGroupBox, QLineEdit, QPlainTextEdit, QProgressBar,
                               QRadioButton, QScrollBar, QStyle, QStyleOptionSlider,
                               QTextEdit, QWidget)
from shiboken6 import isValid

from .geometry import Obstacle, Rect, World
from .widget_spatial_index import WidgetSpatialIndex


@dataclass(frozen=True)
class _Geometry:
    key: str
    candidate: Rect | None
    obstacle: Rect | None
    kind: str


@dataclass(frozen=True)
class _Placement:
    origin: QPointF
    clipped: QRectF
    visible: bool
    explicit_ancestor: bool = False
    generation: int = 0
    child_clip: QRectF | None = None


class WidgetWorld(QObject):
    CONTROL_TYPES = (QAbstractButton, QAbstractSlider, QAbstractSpinBox, QComboBox,
                     QLineEdit, QPlainTextEdit, QTextEdit, QProgressBar)
    CHANGES = {QEvent.Type.Move, QEvent.Type.Resize, QEvent.Type.Show, QEvent.Type.Hide,
               QEvent.Type.ParentChange, QEvent.Type.ChildAdded, QEvent.Type.ChildRemoved,
               QEvent.Type.LayoutRequest, QEvent.Type.DynamicPropertyChange, QEvent.Type.Wheel,
               QEvent.Type.StyleChange, QEvent.Type.ContentsRectChange,
               QEvent.Type.ReadOnlyChange, QEvent.Type.ZOrderChange, QEvent.Type.FontChange}

    def __init__(self, root, ignored, parent=None):
        super().__init__(parent)
        self.root, self.ignored = root, ignored
        self.dirty = True
        self.revision = 0
        self._coordinate_signature = None
        self._world = World(Rect(0, 0, 1, 1), ())
        self._pressed = []
        self._scrollbars = WeakSet()
        self._scrollbar_states = {}
        self._label_states = {}
        self._masks = {}
        self._widgets = WeakValueDictionary()
        # Qt owns the native children; retain their Python wrappers while they
        # are indexed. Otherwise transient parentWidget() wrappers can vanish
        # and a later wrapper has a different id, orphaning an indexed branch.
        # Native destruction and leaving the root remove these references.
        self._nodes = {}
        self._discovered_children = set()
        self._new_parents = WeakValueDictionary()
        self._discovery_timer = QTimer(self)
        self._discovery_timer.setSingleShot(True)
        self._discovery_timer.setInterval(0)
        self._discovery_timer.timeout.connect(self._discover_branches)
        self._parents = {}
        self._children = {}
        self._geometry = {}
        self._placements = {}
        self._placement_stamps = {}
        self._geometry_stamps = {}
        self._placement_generation = 0
        self._local_rects = {}
        self._hidden = {}
        self._child_indexes = {}
        self._external_masks = None
        self._node_epochs = {}
        self._stacking = {}
        self._visibility_epoch = 0
        self._mapping_epoch = 0
        self._coordinate_dirty = True
        self._cached_coordinates = None
        self._last_transform = None
        self._pending = set()
        self._closed = False
        self._full_dirty = True
        self._app = QApplication.instance()
        # A Python reference can outlive either observed widget. Detach the
        # application-wide filter before Qt starts deleting their children,
        # rather than relying on the inventory's own eventual destruction.
        self.root.destroyed.connect(self.close)
        if self.ignored is not self.root:
            self.ignored.destroyed.connect(self.close)
        # Capture the existing direct root children before observing ChildAdded.
        # Later queries must not inspect a new child's unfinished constructor.
        self._register(self.root)
        self._discover_existing_children(id(self.root))
        self._app.installEventFilter(self)

    def _belongs(self, widget):
        # QWidget ancestry stops at native window boundaries. Owned popups
        # are independent windows, not controls in this avatar's viewport.
        return (isinstance(widget, QWidget) and isValid(widget) and isValid(self.root) and isValid(self.ignored)
                and (widget is self.root or self.root.isAncestorOf(widget))
                and (widget is self.root or
                     (widget is not self.ignored and not self.ignored.isAncestorOf(widget))))

    def _register(self, widget):
        if not self._belongs(widget):
            return
        parent = widget.parentWidget()
        if widget is not self.root and id(parent) not in self._nodes:
            # Show can precede lazy discovery of the ancestors. Keep that path
            # coherent without discovering any siblings or descendants.
            self._register(parent)
        identity = id(widget)
        if identity not in self._nodes:
            self._nodes[identity] = widget
            owner = ref(self)
            def destroyed(*args, identity=identity, owner=owner):
                inventory = owner()
                if inventory is not None and isValid(inventory) and not inventory._closed:
                    inventory._remove(identity)
            widget.destroyed.connect(destroyed)
        parent_id = id(parent) if parent is not None else None
        previous = self._parents.get(identity)
        if previous != parent_id:
            self._children.get(previous, set()).discard(identity)
            previous_index = self._child_indexes.get(previous)
            if previous_index is not None:
                previous_index.remove(identity)
            self._stacking.pop(previous, None)
            self._parents[identity] = parent_id
            self._children.setdefault(parent_id, set()).add(identity)
            self._stacking.pop(parent_id, None)
        self._pending.add(identity)
        self._placements.pop(identity, None)
        self._touch(identity)
        self.dirty = self._full_dirty = True

    def _subtree(self, identity):
        pending = [identity]
        while pending:
            current = pending.pop()
            yield current
            pending.extend(self._children.get(current, ()))

    def _invalidate(self, identity):
        # Descendants inherit this epoch when their path is next queried.
        # In particular, scrolling never walks the entire content subtree.
        self._pending.add(identity)
        self._placements.pop(identity, None)
        self._touch(identity)
        self.dirty = self._full_dirty = True

    def _touch(self, identity):
        self._visibility_epoch += 1
        self._node_epochs[identity] = self._visibility_epoch

    def _remove(self, identity):
        for current in tuple(self._subtree(identity)):
            geometry = self._geometry.pop(current, None)
            if geometry is not None:
                self._widgets.pop(geometry.key, None)
                self.revision += 1
            index = self._child_indexes.get(self._parents.get(current))
            if index is not None:
                index.remove(current)
            self._placements.pop(current, None)
            self._placement_stamps.pop(current, None)
            self._geometry_stamps.pop(current, None)
            self._local_rects.pop(current, None)
            self._hidden.pop(current, None)
            self._child_indexes.pop(current, None)
            self._scrollbar_states.pop(current, None)
            self._label_states.pop(current, None)
            self._masks.pop(current, None)
            self._node_epochs.pop(current, None)
            self._stacking.pop(current, None)
            self._nodes.pop(current, None)
            self._discovered_children.discard(current)
            self._pending.discard(current)
            self._children.get(self._parents.pop(current, None), set()).discard(current)
            self._children.pop(current, None)
        self.dirty = self._full_dirty = True
        self._visibility_epoch += 1

    def _discover_branches(self):
        """ChildAdded is delivered inside native widget constructors.

        Reading event.child() there can create a QWidget Shiboken wrapper for
        an unfinished QLineEdit and permanently hide its actual Python type.
        Discover only unknown direct children after the Qt turn has returned.
        Queries deliberately never drain this queue synchronously.
        """
        parents = tuple(self._new_parents.values())
        self._new_parents.clear()
        if self._closed or not isValid(self.root) or not isValid(self.ignored):
            return
        known = set(self._nodes)
        for parent in parents:
            if id(parent) not in known or not self._belongs(parent):
                continue
            # Descendants of a new branch stay lazy until a visible spatial
            # query reaches it, after the native constructors have returned.
            self._discover_existing_children(id(parent))

    def _queue_discovery(self, widget):
        self._discovered_children.discard(id(widget))
        self._new_parents[id(widget)] = widget
        if not self._discovery_timer.isActive():
            self._discovery_timer.start()

    def eventFilter(self, watched, event):
        if getattr(self, "_closed", True):
            return False
        event_type = event.type()
        identity = id(watched)
        if event_type in self.CHANGES:
            if (isinstance(watched, QWidget) and isValid(watched)
                    and isValid(self.root) and isValid(self.ignored)):
                if (watched is self.root or watched is self.ignored
                        or self.ignored.isAncestorOf(watched)
                        or watched.isAncestorOf(self.ignored)):
                    if event_type not in {QEvent.Type.LayoutRequest, QEvent.Type.ZOrderChange}:
                        self._coordinate_dirty = True
                if watched is not self.root and watched.isAncestorOf(self.root):
                    self._coordinate_dirty = True
                    self._invalidate(id(self.root))
            if event_type == QEvent.Type.ChildRemoved:
                self._stacking.pop(identity, None)
                child = event.child()
                if isinstance(child, QWidget) and id(child) in self._nodes:
                    self._invalidate(id(child))
            elif event_type == QEvent.Type.ChildAdded:
                self._stacking.pop(identity, None)
                if self._belongs(watched):
                    self._queue_discovery(watched)
            elif event_type == QEvent.Type.ZOrderChange:
                if identity in self._nodes:
                    self._stacking.pop(self._parents.get(identity), None)
                    self._touch(identity)
            elif event_type == QEvent.Type.LayoutRequest:
                # Layouts subsequently deliver concrete Move/Resize events.
                # A changed label can change a checkbox's solid width alone.
                if self._belongs(watched) and isinstance(watched, (QCheckBox, QRadioButton, QFrame, QGroupBox)):
                    self._pending.add(identity)
                    self._touch(identity)
            elif self._belongs(watched):
                if identity not in self._nodes:
                    # Style/property events also occur during construction.
                    # Register a shown widget itself immediately, but never
                    # inspect its unfinished descendants in an event filter.
                    self._queue_discovery(watched)
                    if event_type != QEvent.Type.Show:
                        return False
                    bounds = watched.rect().translated(watched.mapTo(self.root, QPoint()))
                    if not self.root.rect().intersects(bounds):
                        return False
                    self._register(watched)
                elif event_type == QEvent.Type.ParentChange:
                    if watched is self.root:
                        self._external_masks = None
                    self._stacking.pop(self._parents.get(identity), None)
                    self._register(watched)
                    self._stacking.pop(self._parents.get(identity), None)
                self._invalidate(identity)
            elif identity in self._nodes:
                if event_type == QEvent.Type.ParentChange:
                    self._remove(identity)
                else:
                    self._invalidate(identity)
        if event_type == QEvent.Type.MouseButtonPress and self._belongs(watched):
            widget = watched
            while widget is not self.root and widget is not None:
                if self._is_obstacle(widget):
                    self._pressed.append(self._key(widget))
                    break
                widget = widget.parentWidget()
        return False

    def _key(self, widget):
        return f"{widget.objectName() or type(widget).__name__}:{id(widget)}"

    def widget_for(self, key):
        widget = self._widgets.get(key)
        return widget if self._belongs(widget) else None

    def _mark_dirty(self, *args):
        """Scrollbar signals identify their own thumb; unrelated widgets stay cached."""
        widget = self.sender()
        if self._belongs(widget):
            self._invalidate(id(widget))

    def _is_obstacle(self, widget):
        selected = widget.property("robotObstacle")
        if selected is None and isinstance(widget, (QPlainTextEdit, QTextEdit)) and widget.isReadOnly():
            return False
        return bool(selected) if selected is not None else isinstance(widget, self.CONTROL_TYPES)

    def _root_visible_rect(self, widget):
        """Ancestor-clipped geometry; sibling occlusion does not define solids."""
        if id(widget) in self._nodes:
            return QRectF(self._placement(id(widget)).clipped)
        return self._uncached_visible_rect(widget)

    def _uncached_visible_rect(self, widget):
        rect = QRectF(widget.rect())
        rect.translate(QPointF(self.root.mapFromGlobal(widget.mapToGlobal(QPoint()))))
        ancestor = widget.parentWidget()
        while ancestor is not None:
            origin = self.root.mapFromGlobal(ancestor.mapToGlobal(QPoint()))
            rect = rect.intersected(QRectF(ancestor.rect()).translated(QPointF(origin)))
            if ancestor.isWindow():
                break
            ancestor = ancestor.parentWidget()
        return rect

    def _placement(self, identity, parent=None):
        widget = self._nodes[identity]
        if parent is None and widget is not self.root:
            parent_id = self._parents.get(identity)
            if parent_id in self._nodes:
                parent = self._placement(parent_id)
        self._probe_local((identity,))
        stamp = self._node_epochs.get(identity, 0), parent.generation if parent is not None else 0
        cached = self._placements.get(identity)
        if cached is not None and self._placement_stamps.get(identity) == stamp:
            return cached
        if widget is self.root:
            origin = QPointF()
            clipped = self._uncached_visible_rect(widget)
            visible = widget.isVisible()
            explicit = False
        else:
            if parent is not None:
                local = self._local_rects[identity]
                origin = parent.origin + QPointF(local.left, local.top)
                clipped = QRectF(0, 0, local.width, local.height).translated(origin).intersected(parent.child_clip)
                visible = parent.visible and not self._hidden.get(identity, True)
                parent_widget = self._nodes.get(self._parents.get(identity))
                explicit = (parent.explicit_ancestor or
                            (parent_widget is not self.root and parent_widget.property("robotObstacle") is True))
            else:
                origin = QPointF(self.root.mapFromGlobal(widget.mapToGlobal(QPoint())))
                clipped = self._uncached_visible_rect(widget)
                visible = widget.isVisibleTo(self.root)
                explicit = False
        child_clip = QRectF(clipped)
        mask = self._masks.get(identity)
        if mask is not None and not mask.isEmpty():
            child_clip = child_clip.intersected(QRectF(mask.boundingRect()).translated(origin))
        if widget is self.root and self._external_masks:
            for dependency, mask in self._external_masks.values():
                ancestor = dependency()
                if ancestor is not None and isValid(ancestor) and not mask.isEmpty():
                    offset = QPointF(self.root.mapFromGlobal(ancestor.mapToGlobal(QPoint())))
                    child_clip = child_clip.intersected(QRectF(mask.boundingRect()).translated(offset))
        self._placement_generation += 1
        result = _Placement(origin, clipped, visible, explicit, self._placement_generation, child_clip)
        self._placements[identity] = result
        self._placement_stamps[identity] = stamp
        return result

    def _coordinates(self):
        """Cache geometry chains; poll only the view transform on clean queries."""
        transform = self.ignored.viewportTransform() if isinstance(self.ignored, QGraphicsView) else None
        if (not self._coordinate_dirty and self._cached_coordinates is not None
                and transform == self._last_transform):
            return self._cached_coordinates
        host = QRectF(self.root.rect())
        if not isinstance(self.ignored, QGraphicsView):
            result = host, None, QPointF(), (host.x(), host.y(), host.width(), host.height())
        else:
            viewport = self.ignored.viewport()
            offset = QPointF(viewport.mapFromGlobal(self.root.mapToGlobal(QPoint())))
            inverse, invertible = transform.inverted()
            host = self._root_visible_rect(self.root).intersected(self._root_visible_rect(viewport))
            signature = (offset.x(), offset.y(), host.x(), host.y(), host.width(), host.height(),
                         transform, invertible)
            if not invertible:
                host = QRectF()
            result = host, inverse, offset, signature
        self._cached_coordinates = result
        self._last_transform = transform
        self._coordinate_dirty = False
        return result

    @staticmethod
    def _scene_rect(rect, inverse, offset):
        if rect.isEmpty():
            return Rect(0, 0, 0, 0)
        if inverse is None:
            return Rect(rect.x(), rect.y(), rect.x() + rect.width(), rect.y() + rect.height())
        points = [inverse.map(point + offset) for point in
                  (rect.topLeft(), rect.topRight(), rect.bottomRight(), rect.bottomLeft())]
        return Rect(min(point.x() for point in points), min(point.y() for point in points),
                    max(point.x() for point in points), max(point.y() for point in points))

    @staticmethod
    def _qrect(rect):
        return QRectF(rect.left, rect.top, rect.width, rect.height)

    def _measure(self, widget):
        # _ensure_geometry is called only after the query has prepared this
        # node's ancestor path. Reuse it instead of probing that chain again.
        placement = self._placements[id(widget)]
        if widget is self.root or not placement.visible:
            return None
        candidate = self._is_obstacle(widget) or isinstance(widget, (QFrame, QGroupBox))
        if not candidate or widget.property("robotSurfaceOverlay") is True:
            return None
        rect = placement.clipped
        if rect.isEmpty():
            return None
        support = self._scene_rect(rect, None, QPointF())
        solid = None
        if self._is_obstacle(widget):
            if not placement.explicit_ancestor:
                local = widget.rect()
                if not widget.mask().isEmpty():
                    local = local.intersected(widget.mask().boundingRect())
                if isinstance(widget, (QCheckBox, QRadioButton)) and widget.property("robotObstacle") is None:
                    local.setWidth(min(local.width(), widget.sizeHint().width()))
                if isinstance(widget, QScrollBar):
                    self._scrollbar_states[id(widget)] = self._scrollbar_state(widget)
                    if widget not in self._scrollbars:
                        widget.valueChanged.connect(self._mark_dirty)
                        widget.rangeChanged.connect(self._mark_dirty)
                        self._scrollbars.add(widget)
                    if widget.minimum() == widget.maximum():
                        local = QRect()
                    else:
                        option = QStyleOptionSlider()
                        widget.initStyleOption(option)
                        local = local.intersected(widget.style().subControlRect(
                            QStyle.ComplexControl.CC_ScrollBar, option,
                            QStyle.SubControl.SC_ScrollBarSlider, widget))
                visible = QRectF(local).translated(placement.origin).intersected(rect)
                if visible.width() >= 2 and visible.height() >= 2:
                    solid = self._scene_rect(visible, None, QPointF())
        return _Geometry(self._key(widget), support, solid,
                         str(widget.property("robotKind") or type(widget).__name__))

    @staticmethod
    def _scrollbar_state(widget):
        return (widget.minimum(), widget.maximum(), widget.value(), widget.pageStep(),
                widget.orientation(), widget.invertedAppearance())

    @staticmethod
    def _label_state(widget):
        return widget.text(), widget.icon().cacheKey(), widget.iconSize()

    def _probe_local(self, identities):
        """Silent Qt properties are probed only for spatial neighbours."""
        changed = False
        for identity in identities:
            widget = self._nodes.get(identity)
            if widget is None or not isValid(widget):
                continue
            mask = widget.mask()
            node_changed = False
            if self._masks.get(identity) != mask:
                self._masks[identity] = mask
                node_changed = True
            if (isinstance(widget, QScrollBar)
                    and self._scrollbar_states.get(identity) != self._scrollbar_state(widget)):
                self._scrollbar_states[identity] = self._scrollbar_state(widget)
                node_changed = True
            if (isinstance(widget, (QCheckBox, QRadioButton))
                    and self._label_states.get(identity) != self._label_state(widget)):
                self._label_states[identity] = self._label_state(widget)
                node_changed = True
            if node_changed:
                self._touch(identity)
                self._placements.pop(identity, None)
                self._full_dirty = True
                changed = True
        return changed

    def _probe_external_masks(self):
        """Only the root's known external ancestor chain can clip every query."""
        if self._external_masks is None:
            self._external_masks = {}
            ancestor = self.root.parentWidget()
            while ancestor is not None:
                self._external_masks[id(ancestor)] = ref(ancestor), ancestor.mask()
                if ancestor.isWindow():
                    break
                ancestor = ancestor.parentWidget()
        for identity, (dependency, previous) in tuple(self._external_masks.items()):
            ancestor = dependency()
            if ancestor is None or not isValid(ancestor):
                self._external_masks.pop(identity, None)
                self._invalidate(id(self.root))
            elif (current := ancestor.mask()) != previous:
                self._external_masks[identity] = dependency, current
                self._invalidate(id(self.root))

    def _sync_node(self, identity):
        """Update one child's parent-local entry; never place its descendants."""
        widget = self._nodes.get(identity)
        if not self._belongs(widget):
            self._remove(identity)
            return
        self._masks[identity] = widget.mask()
        self._hidden[identity] = widget.isHidden()
        rect = self._scene_rect(QRectF(widget.geometry()), None, QPointF())
        self._local_rects[identity] = rect
        if widget is self.root:
            return
        parent_id = self._parents.get(identity)
        index = self._child_indexes.get(parent_id)
        if index is None:
            index = self._child_indexes[parent_id] = WidgetSpatialIndex()
        index.update(identity, None if self._hidden[identity] else rect)

    def _ensure_geometry(self, identity, placement):
        if self._geometry_stamps.get(identity) == placement.generation:
            return
        widget = self._nodes.get(identity)
        if widget is None or not isValid(widget):
            return
        # _measure retains its single-widget contract for diagnostics/tests.
        measured = self._measure(widget)
        previous = self._geometry.get(identity)
        self._geometry_stamps[identity] = placement.generation
        if measured != previous:
            if previous is not None:
                self._widgets.pop(previous.key, None)
            if measured is None:
                self._geometry.pop(identity, None)
            else:
                self._geometry[identity] = measured
                if measured.obstacle is not None:
                    self._widgets[measured.key] = widget
            self.revision += 1
            self._full_dirty = True

    def _refresh(self):
        if self._closed or not isValid(self.root) or not isValid(self.ignored):
            return None
        self._probe_external_masks()
        for identity in tuple(self._pending):
            self._pending.discard(identity)
            self._sync_node(identity)
        host, inverse, offset, signature = self._coordinates()
        if signature != self._coordinate_signature:
            self._coordinate_signature = signature
            self.revision += 1
            self._mapping_epoch += 1
            self._visibility_epoch += 1
            self._full_dirty = True
        self.dirty = False
        return host, inverse, offset

    def _discover_existing_children(self, identity):
        """Cold queries discover direct children only along visible branches."""
        if identity in self._discovered_children or identity in self._new_parents:
            # ChildAdded must finish its native constructor before discovery.
            return
        widget = self._nodes.get(identity)
        if not self._belongs(widget):
            return
        self._discovered_children.add(identity)
        for child in widget.children():
            if isinstance(child, QWidget) and id(child) not in self._nodes and self._belongs(child):
                self._register(child)
                self._pending.discard(id(child))
                self._sync_node(id(child))
        self.dirty = bool(self._pending)

    def _children_in(self, identity, region, placement):
        if not placement.visible:
            return ()
        self._discover_existing_children(identity)
        index = self._child_indexes.get(identity)
        if index is None:
            return ()
        clipped = region.intersected(placement.child_clip)
        if clipped.isEmpty():
            return ()
        local = clipped.translated(-placement.origin)
        return index.near(self._scene_rect(local, None, QPointF()))

    def _nodes_in(self, region):
        """Traverse only intersecting parent-local branches, probing their masks."""
        root_id = id(self.root)
        root_placement = self._placement(root_id)
        if region.isEmpty() or not root_placement.visible:
            return ()
        result = []
        pending = [(identity, root_placement)
                   for identity in self._children_in(root_id, region, root_placement)]
        while pending:
            identity, parent = pending.pop()
            widget = self._nodes.get(identity)
            if widget is None or not isValid(widget):
                continue
            placement = self._placement(identity, parent)
            if not placement.visible or not placement.clipped.intersects(region):
                continue
            result.append(identity)
            pending.extend((child, placement) for child in self._children_in(identity, region, placement))
        return tuple(result)

    def _near_ids(self, region, mapping):
        if (not isinstance(region, Rect) or region.width <= 0 or region.height <= 0
                or not all(math.isfinite(v) for v in (region.left, region.top, region.right, region.bottom))):
            return ()
        host, inverse, offset = mapping
        if host.isEmpty():
            return ()
        rect = self._qrect(region)
        if inverse is not None:
            rect = self._last_transform.mapRect(rect).translated(-offset)
        return self._nodes_in(rect.intersected(host))

    def _obstacles(self, identities, mapping, region=None):
        host, inverse, offset = mapping
        result = []
        for identity in identities:
            self._ensure_geometry(identity, self._placements[identity])
            geometry = self._geometry.get(identity)
            if geometry is None or geometry.obstacle is None:
                continue
            rect = self._qrect(geometry.obstacle).intersected(host)
            if rect.width() < 2 or rect.height() < 2:
                continue
            scene = self._scene_rect(rect, inverse, offset)
            if region is None or scene.intersects(region):
                result.append(Obstacle(geometry.key, scene, geometry.kind))
        return tuple(sorted(result, key=lambda item: item.key))

    def snapshot(self):
        mapping = self._refresh()
        if mapping is None:
            return World(Rect(0, 0, 0, 0), (), self.revision)
        # An explicit snapshot visits all visible branches. It never relies on
        # leaf caches left behind by an earlier, smaller local query.
        identities = self._nodes_in(mapping[0])
        obstacles = self._obstacles(identities, mapping)
        if self._full_dirty:
            self._world = World(self._scene_rect(*mapping),
                                obstacles, self.revision)
            self._full_dirty = False
        return self._world

    def snapshot_near(self, region: Rect) -> World:
        """Return nearby solids and the original full viewport bounds."""
        mapping = self._refresh()
        if mapping is None:
            return World(Rect(0, 0, 0, 0), (), self.revision)
        identities = self._near_ids(region, mapping)
        return World(self._scene_rect(*mapping), self._obstacles(identities, mapping, region), self.revision)

    def widgets_near(self, region: Rect) -> tuple[QWidget, ...]:
        """Visible nearby controls and frame candidates for support-edge checks."""
        mapping = self._refresh()
        if mapping is None:
            return ()
        host, inverse, offset = mapping
        result = []
        for identity in self._near_ids(region, mapping):
            self._ensure_geometry(identity, self._placements[identity])
            widget = self._nodes.get(identity)
            geometry = self._geometry.get(identity)
            if geometry is not None and widget is not None and isValid(widget):
                scene = self._scene_rect(self._qrect(geometry.candidate).intersected(host), inverse, offset)
                if scene.intersects(region):
                    result.append(widget)
        return tuple(sorted(result, key=self._key))

    def geometry_stamp(self, region: Rect | None = None):
        """Sync changed parent-local entries, then return a global/local stamp.

        A scene region scopes silent property probes and node epochs to nearby
        controls/occluders and their ancestor generations. View mapping changes
        invalidate either form. No dirty subtree is expanded by this method.
        """
        mapping = self._refresh()
        if mapping is None or region is None:
            return self._visibility_epoch
        identities = self._near_ids(region, mapping)
        return (self._mapping_epoch, self._node_epochs.get(id(self.root), 0),
                tuple(sorted((identity, self._placements[identity].generation) for identity in identities)))

    def children_near(self, parent: QWidget, root_region: QRectF, *, above: QWidget | None = None):
        """Visible direct children in stacking order, optionally above one child.

        The region uses root pixels. Decorative QWidget occluders participate;
        obtaining candidates never walks all siblings on an unchanged frame.
        """
        if self._refresh() is None or not isValid(parent) or id(parent) not in self._nodes:
            return ()
        parent_id = id(parent)
        placement = self._placement(parent_id)
        identities = self._children_in(parent_id, root_region, placement)
        order = self._stacking.get(parent_id)
        if order is None:
            order = {id(child): index for index, child in enumerate(parent.children())
                     if isinstance(child, QWidget)}
            self._stacking[parent_id] = order
        limit = order.get(id(above), -1) if above is not None else -1
        result = []
        for identity in identities:
            widget = self._nodes.get(identity)
            if (widget is not None and isValid(widget) and self._parents.get(identity) == parent_id
                    and order.get(identity, -1) > limit
                    and widget.property("robotSurfaceOverlay") is not True):
                child = self._placement(identity, placement)
                if child.visible and child.clipped.intersects(root_region):
                    result.append(widget)
        return tuple(sorted(result, key=lambda widget: order[id(widget)]))

    def pressed(self):
        result, self._pressed = self._pressed, []
        return result

    @Slot()
    def close(self):
        # The collector may already have emptied this inventory (its attributes are gone)
        # while Qt still reports the death of an observed widget: nothing is left to release.
        if getattr(self, "_closed", True):
            return
        self._closed = True
        if self._app is not None and isValid(self._app):
            self._app.removeEventFilter(self)
        self._app = None
        self._discovery_timer.stop()
        self._new_parents.clear()
        for bar in self._scrollbars:
            if isValid(bar):
                bar.valueChanged.disconnect(self._mark_dirty)
                bar.rangeChanged.disconnect(self._mark_dirty)
        self._scrollbars.clear()
        self._pressed.clear()
        self._widgets.clear()
        self._nodes.clear()
        self._discovered_children.clear()
        self._parents.clear()
        self._children.clear()
        self._geometry.clear()
        self._placements.clear()
        self._placement_stamps.clear()
        self._geometry_stamps.clear()
        self._local_rects.clear()
        self._hidden.clear()
        self._child_indexes.clear()
        self._external_masks = None
        self._scrollbar_states.clear()
        self._label_states.clear()
        self._masks.clear()
        self._node_epochs.clear()
        self._stacking.clear()
        self._pending.clear()
