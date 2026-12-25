"""Local background invalidation for a transparent avatar over opaque widgets."""
from PySide6.QtCore import QPoint, QRectF
from PySide6.QtGui import QRegion
from PySide6.QtWidgets import QWidget
from shiboken6 import isValid


def update_underlay(view, region):
    """Clear old pixels in backing stores owned by nested opaque controls.

    Updating the top-level host alone can exclude opaque children. A synchronous
    QWidget.grab between scene mutations and posted paints then leaves fragments
    in a scroll viewport. Visit only indexed branches intersecting the damage;
    never enumerate the whole widget tree or repaint synchronously.
    """
    world = view.world
    root = world.root
    if not isValid(root) or world._closed or not root.isAncestorOf(view):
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
        pending.extend(world.children_near(widget, QRectF(damage.boundingRect())))
