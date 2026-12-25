"""Visible input targets and paced scrolling of real Qt containers."""
from dataclasses import replace
from time import monotonic

from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtWidgets import QCheckBox, QScrollArea, QStyle, QStyleOptionButton, QToolButton, QWidget
from shiboken6 import isValid


class PositionedTarget:
    """A widget-local input point projected into a one-pixel cursor target."""

    def __init__(self, widget, position):
        self.widget = widget
        self.position = position

    def rect(self):
        return QRect(0, 0, 1, 1)

    def mapTo(self, parent, point):
        local = self.position()
        if not isinstance(local, QPoint):
            raise RuntimeError("Presentation position must be a widget-local QPoint")
        return self.widget.mapTo(parent, local + point)


def target_widget(target):
    return target if isinstance(target, QWidget) else target.widget


def target_rect(target):
    widget = target_widget(target)
    if isinstance(target, QCheckBox):
        option = QStyleOptionButton()
        target.initStyleOption(option)
        return target.style().subElementRect(QStyle.SubElement.SE_CheckBoxClickRect, option, target)
    return target.rect().translated(target.mapTo(widget, QPoint()))


def clipped_rect(target, host, *, allow_disabled=False):
    """Intersect every clipping ancestor, not just QWidget.isVisible()."""
    widget = target_widget(target)
    # Actions can rebuild their cards after a click while the cursor's timer
    # still retains the Python wrapper of the preceding control.
    if not isValid(widget) or not isValid(host):
        return QRect()
    rectangle = target_rect(target)
    parent = widget
    while parent is not None:
        origin = widget.mapFromGlobal(parent.mapToGlobal(QPoint()))
        rectangle = rectangle.intersected(parent.rect().translated(origin))
        if parent is host:
            break
        parent = parent.parentWidget()
    if parent is None or not widget.isVisible() or (not allow_disabled and not widget.isEnabled()):
        return QRect()
    return rectangle


def input_point(target, host, *, allow_disabled=False):
    widget = target_widget(target)
    rectangle = clipped_rect(target, host, allow_disabled=allow_disabled)
    minimum = 1 if isinstance(target, PositionedTarget) else 3
    if rectangle.width() < minimum or rectangle.height() < minimum:
        raise RuntimeError('Цель находится вне видимой области: '
                           + widget.objectName() + '; ' + _visibility_details(widget, host))
    point = rectangle.center()
    hit = host.childAt(widget.mapTo(host, point))
    if hit is None and widget is host:
        hit = host
    if hit is None or not (hit is widget or widget.isAncestorOf(hit)):
        raise RuntimeError('Цель перекрыта другим блоком: ' + widget.objectName())
    return point


def _visibility_details(widget, host):
    """Keep clipping and scroll limits in a failed live run's report."""
    rows = []
    parent = widget
    while parent is not None:
        row = (f'{type(parent).__name__}({parent.objectName()}) '
               f'geometry={parent.geometry().getRect()} '
               f'visible={parent.isVisible()}')
        if isinstance(parent, QScrollArea):
            row += ' scroll=' + repr([
                (bar.minimum(), bar.value(), bar.maximum())
                for bar in (parent.horizontalScrollBar(), parent.verticalScrollBar())
            ])
        rows.append(row)
        if parent is host:
            break
        parent = parent.parentWidget()
    return ' -> '.join(rows)


class VisibleTarget:
    def __init__(self, target, host, *, allow_disabled=False):
        self.target, self.host = target, host
        self.allow_disabled = allow_disabled

    def isVisible(self):
        return not clipped_rect(self.target, self.host, allow_disabled=self.allow_disabled).isEmpty()

    def is_alive(self):
        return isValid(target_widget(self.target)) and isValid(self.host)

    def rect(self):
        return QRect(QPoint(), clipped_rect(self.target, self.host,
                                            allow_disabled=self.allow_disabled).size())

    def mapTo(self, host, point):
        rectangle = clipped_rect(self.target, self.host, allow_disabled=self.allow_disabled)
        return target_widget(self.target).mapTo(host, rectangle.topLeft()+point)


def animate_presentation(settle, seconds, update):
    """Interpolate on the owner's existing polling turns within one timed hold.

    Late paints skip expired intermediate positions instead of starting another
    relative delay. Both current execution owners retain their wait diagnostics,
    cancellation, and timeout contract; this function owns no timer.
    """
    owner = getattr(settle, "__self__", None)
    execution = getattr(owner, "ex", owner)
    clock = getattr(execution, "clock", None)
    now = clock.elapsed if clock is not None else monotonic
    started = now()
    condition = settle(seconds)
    predicate = (condition.predicate if hasattr(condition, "predicate") else condition[0])

    def advance():
        progress = min(1., max(0., (now() - started) / seconds)) if seconds > 0 else 1.
        update(progress * progress * (3 - 2 * progress))
        return predicate()

    if hasattr(condition, "predicate"):
        return replace(condition, predicate=advance)
    return (advance, *condition[1:])


def scroll_bar(tour, area, bar, value):
    start = bar.value()
    value = max(bar.minimum(), min(bar.maximum(), round(value)))
    if start == value:
        return start
    horizontal = bar.orientation() == Qt.Orientation.Horizontal

    def current_bar():
        if not isValid(area):
            raise RuntimeError('Область прокрутки удалена во время демонстрации')
        return area.horizontalScrollBar() if horizontal else area.verticalScrollBar()
    from ..demo_timing import emit_timing
    execution = getattr(tour, 'ex', tour)
    emit_timing(execution, 'scroll_start', target=area.objectName() or type(area).__name__,
                from_value=start, to_value=value)
    viewport = area.viewport()
    region = clipped_rect(viewport, tour.host)
    if region.isEmpty():
        raise RuntimeError('Область прокрутки сама находится вне кадра')
    tour.overlay.avoid(region.translated(viewport.mapTo(tour.host, QPoint())))
    # The scrolling content may move the previous target. Keep the cursor at
    # its last position instead of sending it to the viewport centre.
    tour.cursor.freeze()
    # The real scrollbar follows elapsed time; busy layouts do not extend the
    # animation by adding a fresh hold for each missed intermediate position.
    # A tab reflow can replace its native scrollbar during a yielded frame.
    # Keep the area/axis binding and resolve its current control on every tick.
    yield animate_presentation(tour._settle, tour.timing.scroll,
                               lambda eased: current_bar().setValue(round(start+(value-start)*eased)))
    current_bar().setValue(value)
    final_value = current_bar().value()
    emit_timing(execution, 'scroll_end', target=area.objectName() or type(area).__name__,
                value=final_value)
    return final_value


def reveal_target(tour, target, *, allow_disabled=False):
    if target is None:
        raise RuntimeError('Отсутствует цель демонстрации')
    widget = target_widget(target)
    focus = getattr(tour, 'panel_focus', None)
    revealed = False
    if focus is not None:
        previous_height = focus.original_height
        yield from focus.focus(widget)
        revealed = focus.original_height != previous_height
    from screen_selector.cv.panel.panel_block import PanelBlock
    blocks = []
    ancestor = widget.parentWidget()
    while ancestor is not None and ancestor is not tour.host:
        if isinstance(ancestor, PanelBlock) and ancestor.display_mode() == 'collapsed':
            toggle = ancestor.findChild(QToolButton, options=Qt.FindChildOption.FindDirectChildrenOnly)
            if toggle is not None and widget is not toggle:
                blocks.append(toggle)
        ancestor = ancestor.parentWidget()
    for toggle in reversed(blocks):
        # Open the actual visible heading, including cursor and normal input.
        # A deliberately hidden block remains unavailable.
        yield from tour._click_widget(toggle)
        revealed = True
    if not widget.isVisible() or (not allow_disabled and not widget.isEnabled()):
        raise RuntimeError('Контрол скрыт или отключён: ' + widget.objectName())
    areas = []
    parent = widget.parentWidget()
    while parent is not None and parent is not tour.host:
        if isinstance(parent, QScrollArea):
            areas.append(parent)
        parent = parent.parentWidget()
    # Scrolling yields to Qt: responsive forms can reflow while the animation
    # runs. Recalculate from the actual geometry instead of trusting its first
    # position. Keep a bound so an unstable or unscrollable layout still fails.
    for _ in range(4):
        moved = False
        # Reveal outer docks before scrolling the block inside them.
        for index in reversed(range(len(areas))):
            area = areas[index]
            anchor = target
            if index:
                inner_viewport = areas[index-1].viewport()
                inner_target = target_rect(target).translated(widget.mapTo(inner_viewport, QPoint()))
                # A tall inner viewport may exceed the outer dock. Centering
                # that whole viewport can keep its visible top controls clipped.
                # Reveal the actual control once its inner scroll has exposed it.
                if not inner_viewport.rect().contains(inner_target):
                    anchor = inner_viewport
            for horizontal in (True, False):
                rect = target_rect(anchor).translated(target_widget(anchor).mapTo(area.viewport(), QPoint()))
                viewport = clipped_rect(area.viewport(), tour.host).adjusted(12, 12, -12, -12)
                if horizontal:
                    bar = area.horizontalScrollBar()
                    start, end, low, high = rect.left(), rect.right(), viewport.left(), viewport.right()
                else:
                    bar = area.verticalScrollBar()
                    start, end, low, high = rect.top(), rect.bottom(), viewport.top(), viewport.bottom()
                delta = start-low if start < low else end-high if end > high else 0
                if end-start > high-low:
                    delta = (start+end-low-high)/2
                before = bar.value()
                final_value = yield from scroll_bar(tour, area, bar, bar.value()+delta)
                moved = moved or final_value != before
        if not moved:
            break
        revealed = True
        yield tour._settle(tour.timing.feedback)
        if clipped_rect(target, tour.host, allow_disabled=allow_disabled).contains(target_rect(target)):
            break
    rectangle = clipped_rect(target, tour.host, allow_disabled=allow_disabled)
    tour.overlay.avoid(rectangle.translated(widget.mapTo(tour.host, QPoint())))
    if revealed:
        yield tour._settle(tour.timing.feedback)
    # A window-state change posts another layout pass. Keep the visibility
    # guard, but allow that bounded reflow before refusing a real control.
    for attempt in range(3):
        try:
            input_point(target, tour.host, allow_disabled=allow_disabled)
            break
        except RuntimeError:
            if attempt == 2:
                raise
            yield tour._settle(tour.timing.feedback)


def reveal_together(tour, targets):
    """Frame expanded controls together, preserving every clipping ancestor.

    Inner scrolling exposes the actual controls first. Each outer scrollbar
    then frames their union, so revealing a lower heading cannot hide the
    preview above it. Temporary dock space is enlarged only if necessary.
    """
    targets = tuple(targets)
    areas = {}
    for target in targets:
        widget = target_widget(target)
        if not isValid(widget):
            raise RuntimeError('Совместная цель демонстрации уничтожена')
        if not widget.isVisible():
            raise RuntimeError('Совместная цель скрыта: ' + widget.objectName())
        ancestors = []
        parent = widget.parentWidget()
        while parent is not None and parent is not tour.host:
            ancestors.append(parent)
            parent = parent.parentWidget()
        if parent is None:
            raise RuntimeError('Совместная цель находится вне окна демонстрации')
        for depth, parent in enumerate(reversed(ancestors)):
            if isinstance(parent, QScrollArea):
                areas.setdefault(parent, (depth, []))[1].append(target)

    for _ in range(4):
        resized = False
        for area, (_depth, related) in sorted(areas.items(), key=lambda entry: -entry[1][0]):
            viewport = area.viewport()
            bounds = QRect()
            for target in related:
                widget = target_widget(target)
                bounds = bounds.united(target_rect(target).translated(widget.mapTo(viewport, QPoint())))
            deficit = bounds.height() - viewport.height()
            focus = getattr(tour, 'panel_focus', None)
            if deficit > 0 and focus is not None and focus.dock.isAncestorOf(area):
                before = focus.dock.height()
                yield from focus._resize(before + deficit + 24)
                if focus.dock.height() > before:
                    resized = True
                    break  # Responsive columns may reflow; read their new bounds.
            # A constrained dock can fit the complete controls while leaving
            # less than the usual 12-pixel margin. Spend only spare space.
            x_margin = max(0, min(12, (viewport.width()-bounds.width())//2))
            y_margin = max(0, min(12, (viewport.height()-bounds.height())//2))
            available = viewport.rect().adjusted(x_margin, y_margin, -x_margin, -y_margin)
            for horizontal in (True, False):
                if horizontal:
                    bar = area.horizontalScrollBar()
                    start, end, low, high = bounds.left(), bounds.right(), available.left(), available.right()
                else:
                    bar = area.verticalScrollBar()
                    start, end, low, high = bounds.top(), bounds.bottom(), available.top(), available.bottom()
                delta = start-low if start < low else end-high if end > high else 0
                yield from scroll_bar(tour, area, bar, bar.value()+delta)
        yield tour._settle(tour.timing.feedback)
        if not resized and all(clipped_rect(target, tour.host).contains(target_rect(target)) for target in targets):
            return
    details = ' | '.join(_visibility_details(target_widget(target), tour.host) for target in targets)
    raise RuntimeError('Цели демонстрации не помещаются вместе: ' + details)


def reveal_item(tour, view, index):
    """Use the view's own item/pixel scroll policy to calculate the destination."""
    yield from reveal_target(tour, view)
    bars = (view.horizontalScrollBar(), view.verticalScrollBar())
    before = [bar.value() for bar in bars]
    if callable(index):
        index = index()
    view.scrollTo(index)
    after = [bar.value() for bar in bars]
    for bar, value in zip(bars, before):
        bar.setValue(value)
    for bar, value in zip(bars, after):
        yield from scroll_bar(tour, view, bar, value)
