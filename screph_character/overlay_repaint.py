"""Local background invalidation for a transparent avatar over opaque widgets."""
from PySide6.QtCore import QPoint, QRect, QRectF
from PySide6.QtGui import QRegion
from PySide6.QtWidgets import QWidget
from shiboken6 import isValid


def update_underlay(view, region):
    """Clear old pixels in backing stores owned by nested opaque controls.

    Updating the top-level host alone can exclude opaque children. A synchronous
    QWidget.grab between scene mutations and posted paints then leaves fragments
    in a scroll viewport. QWidget.setMask has the same limit: it exposes the
    departed area of the parent, never of an opaque sibling above it. Visit only
    branches intersecting the damage; never enumerate the whole widget tree or
    repaint synchronously.
    """
    world = view.world
    if world._closed:
        return
    # An actor without widget surfaces indexes only its own viewport, but its
    # pixels still lie over the parent's children.
    indexed = isValid(world.root) and world.root.isAncestorOf(view)
    root = world.root if indexed else view.parentWidget()
    if root is None:
        return
    damage = region.translated(view.mapTo(root, QPoint()))
    pending = [root]
    while pending:
        widget = pending.pop()
        origin = widget.mapTo(root, QPoint())
        local = damage.translated(-origin).intersected(QRegion(widget.rect()))
        if local.isEmpty():
            continue
        # Item views overload update(QModelIndex); invalidate their QWidget
        # backing store explicitly instead of dispatching that unrelated API.
        QWidget.update(widget, local)
        pending.extend(world.children_near(widget, QRectF(damage.boundingRect())) if indexed
                       else _visible_children(widget, view))


def tiled_mask(region, tile=64):
    """Cover the artwork with whole tiles, so that most frames keep the same mask.

    QWidget.setMask repaints the entire parent outside the new mask. A mask that
    follows the exact pose therefore redraws the header, buttons and scroll bars
    of the host on every frame of a flight.
    """
    bounds = region.boundingRect()
    tiles = QRegion()
    for y in range(bounds.top() // tile * tile, bounds.bottom() + 1, tile):
        for x in range(bounds.left() // tile * tile, bounds.right() + 1, tile):
            cell = QRect(x, y, tile, tile)
            if region.intersects(cell):
                tiles |= QRegion(cell)
    return tiles


def _visible_children(parent, view):
    return [child for child in parent.children()
            if isinstance(child, QWidget) and child is not view and child.isVisible() and not child.isWindow()]
