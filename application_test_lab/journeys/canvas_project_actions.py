"""Every catalogued Canvas action on a copy of a large project.

Opens a disposable copy (by default of the permanent reference copy, see
``application_test_lab.reference_project``), moves Capture to the frame with
the most visible markup and runs each action of ``canvas_actions.catalog``
through real widgets. Document actions also pass the Undo/Redo invariant of the
harness. The report lists passed, failed, skipped, external and not yet
automated actions; only failures fail the scenario unless ``require_complete``.
"""

from __future__ import annotations

from collections import Counter
import json

from .base import LiveJourneyExecution, PrerequisiteUnavailable

SCENARIO_ID = "canvas.project-actions"
# A frame smaller than this on the fitted view is too small to aim at reliably.
MIN_SUBJECT_PX = 18


def _frame_refs(canvas):
    refs = Counter()
    for item in list(canvas.elements_map.values()) + list(canvas.features_map.values()):
        ref = str((getattr(item, "properties", None) or {}).get("geometry_source_frame_ref") or "")
        if ref:
            refs[ref] += 1
    return refs


def _frame_index(manager, frame_ref):
    from screen_selector.capture.domain.temporal_identity import SourceFrameRef

    key, _colon, ordinal = frame_ref.rpartition(":")
    asset, _at, revision = key.rpartition("@")
    if not ordinal.isdecimal():
        return None
    placements = manager.timeline_mapping_service().project_source_ref(SourceFrameRef(asset, revision, int(ordinal)))
    return placements[0].timeline_frame_index if placements else None


def _visible(canvas, item):
    from screen_selector.selector.application.authoring.availability import canvas_source_affinity

    return canvas_source_affinity(canvas, item) == "current"


def _assign_subjects(h):
    from screen_selector.selector.domain.selection_subject import SelectionSubject

    canvas, scale = h.canvas, h.view.scale_factor
    image = canvas.image_source.image
    width, height = image.width(), image.height()

    def size_ok(bounds):
        x1, y1, x2, y2 = bounds
        w, h_ = x2 - x1, y2 - y1
        return (w * scale >= MIN_SUBJECT_PX and h_ * scale >= MIN_SUBJECT_PX
                and w * h_ < 0.25 * width * height and x1 >= 0 and y1 >= 0 and x2 <= width and y2 <= height)

    elements = []
    for identity, item in canvas.elements_map.items():
        if identity in canvas.hidden_element_ids or not _visible(canvas, item):
            continue
        subject = SelectionSubject.element(identity)
        bounds = h.scene.bounds(subject)
        if size_ok(bounds):
            elements.append((bounds, subject))
    # Prefer frames that do not overlap others: clicks then reach them unambiguously.
    def overlaps(a, b):
        return not (a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1])
    free = [(b, s) for b, s in elements if sum(overlaps(b, other) for other, _ in elements) == 1]
    free.sort(key=lambda row: -(row[0][2] - row[0][0]) * (row[0][3] - row[0][1]))
    for role, (_bounds, subject) in zip(("element", "element2", "element3"), free):
        h.subjects[role] = subject
    children = {}
    for identity, item in canvas.elements_map.items():
        parent = str(getattr(item, "parent_id", "") or "")
        if parent:
            children.setdefault(parent, []).append(identity)
    parents = [s for _b, s in elements if s.id in children]
    if parents:
        h.subjects["parent"] = parents[0]
    for identity, item in canvas.features_map.items():
        if identity in canvas.hidden_feature_ids or not _visible(canvas, item):
            continue
        subject = SelectionSubject.feature(identity)
        if size_ok(h.scene.bounds(subject)):
            h.subjects["feature"] = subject
            break
    visible_ids = {s.id for _b, s in elements}
    for identity, edge in canvas.edges_map.items():
        ends = [str(getattr(getattr(edge, end, None), "id", "") or "") for end in ("source", "target")]
        if all(end in visible_ids for end in ends):
            h.subjects["edge"] = identity
            break
    # An empty place: a point no visible frame covers, away from the borders.
    for gy in range(6, 0, -1):
        for gx in range(1, 7):
            x, y = width * gx / 7, height * gy / 7
            if not any(b[0] - 50 <= x <= b[2] + 50 and b[1] - 40 <= y <= b[3] + 40 for b, _ in elements):
                h.subjects["empty_point"] = (x, y)
                break
        if "empty_point" in h.subjects:
            break


def _choose_frame(ex, h):
    capture = ex.selector.screen_capture_widget
    manager = capture.controller.model.frame_manager
    refs = _frame_refs(ex.canvas)
    chosen = None
    for frame_ref, _count in refs.most_common(20):
        index = _frame_index(manager, frame_ref)
        if index is not None:
            chosen = (index, frame_ref)
            break
    if chosen is None:
        raise PrerequisiteUnavailable("В проекте нет кадров таймлайна с разметкой")
    index, frame_ref = chosen
    capture.go_to_frame(index)
    yield ex.wait(lambda: str(getattr(ex.canvas.image_source, "frame_ref", "") or "") == frame_ref,
                  "Кадр с разметкой открыт на Canvas", 60)
    # The ordinary way to work on a project of this size: markup of the current frame only.
    ex.canvas.set_object_display_mode("current_image")
    ex.final_evidence["object_display_mode"] = str(ex.canvas.object_display_mode)
    ex.selector.fit_zoom()
    yield ex.settle(0.5)
    _assign_subjects(h)
    ex.final_evidence["frame"] = {"index": index, "frame_ref": frame_ref,
                                  "subjects": {k: str(v) for k, v in h.subjects.items()}}


def _write_report(ex, h, *, complete):
    """Rewritten after every action: a background failure that stops the journey keeps the results so far."""
    counts = dict(Counter(record.get("status", "running") for record in h.results.values()))
    report = {"complete": complete, "counts": counts, "frame": ex.final_evidence.get("frame"),
              "input": ex.final_evidence["input"], "actions": h.results}
    path = ex.output / "canvas-project-actions.json"
    path.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    ex.final_evidence.update(canvas_actions_report=str(path), canvas_actions=counts)


def _leave_without_autosave(manager):
    """Closing Screph always autosaves the project, in the GUI thread. For this 1.3 GB copy that
    outlasts the session's shutdown deadline, and the copy is thrown away: give up the write and
    let a background one stop at its next checkpoint, as ``save_auto_save_now`` itself does."""
    def discard(*, skip_unchanged: bool = False):
        manager._cancel_focus_autosave()
        manager._autosave_rerun_requested = False
        manager._autosave_generation += 1
        manager._autosave_superseded_before = manager._autosave_generation
        return True, manager.get_auto_save_filepath()

    manager.save_auto_save_now = discard


def canvas_project_actions(ex):
    from .project_performance import open_project_copy

    try:
        try:
            yield from open_project_copy(ex)
        except RuntimeError:
            # The load transaction keeps its reason in the report, not in the log.
            report = getattr(ex.canvas.data_manager, "current_load_report", None)
            ex.final_evidence["load_report"] = json.loads(json.dumps(report, default=str))
            raise
        yield from _project_actions(ex)
    finally:
        _leave_without_autosave(ex.canvas.data_manager)


def _project_actions(ex):
    from ..canvas_actions.catalog import ACTIONS
    from ..canvas_actions.drivers import DRIVERS
    from ..canvas_actions.harness import ActionHarness
    from ..window_input import keyboard_layout

    h = ActionHarness(ex)
    # Window messages are translated with the user's current layout, as real keys are.
    ex.final_evidence["input"] = {"kind": h.input.name, "keyboard_layout": keyboard_layout()}
    yield from _choose_frame(ex, h)
    surfaces = {item.strip() for item in str(ex.parameters.get("surfaces") or "").split(",") if item.strip()}
    wanted = {item.strip() for item in str(ex.parameters.get("actions") or "").split(",") if item.strip()}
    selected = [a for a in ACTIONS if (not surfaces or a.surface in surfaces) and (not wanted or a.id in wanted)]
    for action in selected:
        if action.external:
            h.results[action.id] = {"surface": action.surface, "status": "external", "detail": action.external}
            continue
        drive = DRIVERS.get(action.id)
        if drive is None:
            h.results[action.id] = {"surface": action.surface, "status": "pending"}
            continue
        yield from h.run(action, drive)
        _write_report(ex, h, complete=False)
    _write_report(ex, h, complete=True)
    # A background autosave cannot stop while it copies CV reference images: closing during it
    # outlasts the session's shutdown deadline.
    manager = ex.canvas.data_manager
    _leave_without_autosave(manager)
    manager.save_auto_save_now()
    yield ex.wait(lambda: not manager.autosave_in_progress, "Фоновое автосохранение копии закончилось", 180)
    failed = sorted(i for i, r in h.results.items() if r["status"] == "failed")
    ex.check("Действия Canvas без отказов", [], failed, matches=not failed)
    if ex.parameters.get("require_complete"):
        missing = sorted(i for i, r in h.results.items() if r["status"] in ("pending", "skipped"))
        ex.check("Все действия Canvas проверены", [], missing, matches=not missing)


def create_execution(context, parameters, parent=None):
    return LiveJourneyExecution(context, scenario_id=SCENARIO_ID, parameters=parameters,
                                journey=canvas_project_actions, parent=parent, prepare=False,
                                retain_project=True)
