"""Frame the P0 lesson with the existing dock, splitters and scrolling."""
from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QLabel

from ..guided_tour.visibility import clipped_rect, reveal_target, scroll_bar
from .evidence import SequenceDemoOwnerGap


def result_space(nav):
    """Give the result room; OverviewNavigation owns restoration of these ports."""
    workspace, ex = nav.workspace, nav.ex
    # A native project reopen may replace widgets. Remember each new owner
    # before changing its presentation, without retaining an old workspace.
    nav._remember_splitters(workspace)
    nav._remember_scrolls(workspace)
    yield from ex.presentation.panel_focus.focus(workspace)
    selector, dock = ex.selector, ex.selector.capture_dock
    selector.resizeDocks([dock], [round(selector.height() * .78)], Qt.Orientation.Vertical)
    yield ex.settle(ex.presentation.timing.panel_resize)
    callback = ex.presentation.panel_focus.after_resize
    if callback is not None:
        callback()

    total = max(1, sum(workspace.workspace_splitter.sizes()))
    workspace.workspace_splitter.setSizes((120, 80, 80, total))
    workspace.results_splitter.setSizes((80, max(1, workspace.results_splitter.height())))
    inspector = workspace.results_content_splitter.widget(1)
    inspector_width = max(inspector.minimumWidth(), inspector.minimumSizeHint().width())
    workspace.results_content_splitter.setSizes((
        max(1, workspace.results_content_splitter.width() - inspector_width), inspector_width))
    yield ex.settle(ex.presentation.timing.feedback)


def show_result(nav, target, name):
    """Show one complete graph or table, separately from the source frame."""
    yield from result_space(nav)
    # Place the result at the top of its existing viewport. Metadata above it
    # remains reachable; it need not occupy the lesson's result shot.
    yield from reveal_target(nav.ex.presentation, target)
    heading = None
    if target is nav.workspace.result_viewport_table:
        layout = target.parentWidget().layout()
        item = layout.itemAt(layout.indexOf(target) - 1)
        heading = item.widget() if item is not None else None
        if not isinstance(heading, QLabel):
            raise SequenceDemoOwnerGap("Sequence frame table has no preceding heading")
    area = nav.workspace.content_scroll
    bar = area.verticalScrollBar()
    top = heading if heading is not None else target
    yield from scroll_bar(nav.ex.presentation, area, bar,
                          bar.value() + top.mapTo(area.viewport(), QPoint()).y() - 12)
    yield from nav.ex.presentation.point(target)
    if target is nav.workspace.result_viewport_table:
        frame = nav.workspace.snapshot.selection.timeline_frame_index
        item = next((target.item(row, 0) for row in range(target.rowCount())
                     if target.item(row, 0).data(Qt.ItemDataRole.UserRole) == frame), None)
        if item is not None:
            target.scrollToItem(item)
            point = target.visualItemRect(item).center()
            yield from nav.ex.presentation.point(target.viewport(), position=lambda: point)
    rectangle = clipped_rect(target, nav.ex.selector, allow_disabled=True)
    visible = rectangle.contains(target.rect())
    receipt = dict(view=name, target=target.objectName(),
                   size=[target.width(), target.height()],
                   clipped_rect=list(rectangle.getRect()), fully_visible=visible,
                   position=list(target.mapTo(nav.ex.selector, QPoint()).toTuple()))
    nav.ex.final_evidence.setdefault("sequence_scene_composition", []).append(receipt)
    if not visible:
        raise SequenceDemoOwnerGap("Sequence result layout clips the lesson's " + name)
    if heading is not None:
        heading_rect = clipped_rect(heading, nav.ex.selector)
        receipt["heading"] = dict(text=heading.text(),
            clipped_rect=list(heading_rect.getRect()),
            fully_visible=heading_rect.contains(heading.rect()))
        if not receipt["heading"]["fully_visible"]:
            raise SequenceDemoOwnerGap("Sequence frame table heading is clipped")
    yield nav.ex.settle(nav.ex.presentation.timing.result_hold)
    return receipt


def parameter_space(nav, control):
    """Prepare the real form before initial input or return from results."""
    workspace, ex = nav.workspace, nav.ex
    nav._remember_splitters(workspace)
    nav._remember_scrolls(workspace)
    yield from ex.presentation.panel_focus.focus(control)
    panel = workspace.inline_settings
    form = control.parentWidget()
    sizes = workspace.workspace_splitter.sizes()
    # QScrollArea's preferred height may be shorter than this form. Reserve
    # its full extent and the 12px reveal_target margin on both sides.
    form_height = max(form.height(), form.sizeHint().height()) + 24
    height = max(sizes[2], panel.sizeHint().height(), panel.minimumSizeHint().height()
                 + max(0, form_height - panel.editor_scroll.minimumHeight()))
    sizes[3] = max(workspace.results_frame.minimumHeight(), sizes[3] - (height - sizes[2]))
    sizes[2] = height
    workspace.workspace_splitter.setSizes(sizes)
    yield ex.settle(ex.presentation.timing.feedback)
    # Expose the nested scroll port from outside before asking the shared
    # revealer to scroll inside it. A freshly mounted editor may start below
    # the outer viewport even when its own form geometry is already valid.
    yield from reveal_target(ex.presentation, panel.editor_scroll)
    # The form contains both labels and values. Revealing just the spinbox
    # cannot make a child scroll area fit inside a compressed ancestor.
    yield from reveal_target(ex.presentation, form)
    rectangle = clipped_rect(form, ex.selector)
    if not rectangle.contains(form.rect()):
        raise SequenceDemoOwnerGap(
            f"Sequence parameter form is clipped: form={form.rect().getRect()}, "
            f"visible={rectangle.getRect()}, panel={panel.height()}, "
            f"hint={panel.sizeHint().height()}, minimum_hint={panel.minimumSizeHint().height()}, "
            f"editor_viewport={panel.editor_scroll.viewport().size().toTuple()}")


def show_parameter(nav, control, name):
    """Keep the real label and edited value in their own readable shot."""
    yield from parameter_space(nav, control)
    yield from nav.ex.presentation.point(control.parentWidget())
    yield nav.ex.settle(nav.ex.presentation.timing.result_hold)
    return nav.ex.screenshot(name)
