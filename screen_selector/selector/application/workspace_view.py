"""What the person has in front of them in the Selector: a light read for agents."""

from PySide6.QtCore import QThread

from screen_selector.selector.domain.selection_subject import SelectionSubjectKind
from screen_selector.selector.ui.shell.info_dock_tabs import CHAT
from ui_common.application_surfaces import live_window

from .canvas_object_inventory import frame_places, object_rows

MAX_VIEW_OBJECTS = 50
MAX_VIEW_IDS = 1000
_TABS = {"capture": "screen_capture_widget", "processing": "cv_panel_scroll",
         "sequences": "sequence_workspace_tab_page", "features": "feature_assets_review_widget",
         "image": "image_analysis_widget", "learning": "learning_workspace_tab"}


def workspace_view(window) -> dict:
    """The open tab, project, shown frame, selection and timeline range of a Selector window.

    ``window`` is the Selector window or None; a closed one is reported as
    ``{"window": None}`` and is not opened. GUI thread only. The read finishes
    no human edit, changes no selection and restates or hashes no project
    object outside the selection: it costs milliseconds in a large project and
    a drag in progress is reported as the project holds it.
    """
    window = live_window(window)
    if window is None:
        return {"window": None}
    if QThread.currentThread() != window.thread():
        raise RuntimeError("workspace.gui_thread_required")
    canvas = window.canvas_controller
    return {
        "window": {"title": window.windowTitle(), "visible": window.isVisible(),
                   "minimized": window.isMinimized(), **_open_tabs(window)},
        "project": {
            "path": str(canvas.current_project_file_path or ""),
            "id": str(canvas.data_manager.current_project_id or ""),
            "name": str(canvas.current_project_name or ""),
            "unsaved": bool(not window.project_undo_service.is_clean or window.unsaved_changes)},
        "shown_frame": _shown_frame(canvas, window.screen_capture_widget),
        **_selection(canvas),
        "timeline_ranges": [
            {"start_frame": start, "end_frame": end}
            for start, end in window.screen_capture_widget.get_selected_timeline_frame_ranges()],
        "processing_node": _processing_node(window.cv_panel_widget),
    }


def _open_tabs(window):
    """Titles as the person reads them; a hidden panel has no open tab."""
    tab = panel = None
    if window.capture_dock is not None and not window.capture_dock.isHidden():
        tabs = window.capture_tabs
        page = tabs.currentWidget()
        tab = {"key": next((key for key, name in _TABS.items()
                            if page is not None and getattr(window, name, None) is page), ""),
               "title": tabs.tabText(tabs.currentIndex())}
    if window.info_dock is not None and not window.info_dock.isHidden():
        side, tabs = window.info_dock_tabs, window.info_panel_widget.tabs
        panel = {"title": side.title() if side.current() == CHAT else tabs.tabText(tabs.currentIndex())}
    return {"tab": tab, "side_panel": panel}


def _shown_frame(canvas, capture):
    source = canvas.image_source
    if source is None:
        return None
    address = str(source.frame_ref or "")
    place = (frame_places(canvas, [address])[address] if address
             else {"frame_ref": None, "clip_id": None, "frame_index": None})
    return {**place, "frame_count": capture.get_frame_count() if place["frame_index"] is not None else None,
            "image_ref": str(source.source_ref or ""), "width": source.width, "height": source.height}


def _selection(canvas):
    """The selection as Canvas objects, in the order the person made it."""
    active = canvas.selection_subject
    stores = {SelectionSubjectKind.ELEMENT: canvas.elements_cache, SelectionSubjectKind.FEATURE: canvas.features_cache,
              SelectionSubjectKind.EDGE: canvas.edges_map}

    def existing(subjects):
        return [(subject.kind.value, subject.id) for subject in subjects if subject.id in stores.get(subject.kind, ())]

    # A single click makes an object active without putting it into the set.
    objects = existing(canvas.selection_set or (active,))
    active_objects = existing((active,))
    rows = object_rows(canvas, [*objects[:MAX_VIEW_OBJECTS], *active_objects])
    selection = {"total_count": len(objects), "objects": rows[:len(rows) - len(active_objects)]}
    rest = objects[MAX_VIEW_OBJECTS:MAX_VIEW_OBJECTS + MAX_VIEW_IDS]
    if rest:
        selection["other_ids"] = {kind: [identity for owner, identity in rest if owner == kind]
                                  for kind in sorted({owner for owner, _ in rest})}
    return {"selection": selection, "active_object": rows[-1] if active_objects else None}


def _processing_node(panel):
    """The step or graph node selected in the processing tab."""
    stage = panel.preview_selection.active_stage()
    return {"id": stage[0], "title": stage[1]} if stage is not None else None
