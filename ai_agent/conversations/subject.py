"""What a conversation is about: a named object, or whatever is selected on Canvas.

A conversation opened about an object keeps it while the selection moves on. A
conversation opened without one takes the selection each time a task is sent.
"""

from __future__ import annotations

from dataclasses import replace
import os

from ..contracts import AgentContextSnapshot

SUBJECT_SOURCE = "subject_source"
SUBJECT_MISSING = "subject_missing"
_SUBJECT_PROJECT = "subject_project"
_NAMED, _SELECTION = "named", "selection"
_STORES = {"element": "elements_cache", "feature": "features_cache",
           "edge": "edges_map", "match": "feature_matches_map"}
_KINDS = {*_STORES, "image_series_entry"}
# Leases, prepared sequences and window identities die with the window that owned them.
_SAVED_METADATA = ("entrypoint", "selected_ids", "selected_element_ids", SUBJECT_SOURCE,
                   "agent_event", "event_kind", "event_id", "ui_ref", "hint_id")


def concerns_canvas(context: AgentContextSnapshot | None) -> bool:
    """Training, calibration and settings windows keep the subject their owner gave them."""
    return context is not None and (context.source == "selector" or "entrypoint" in context.metadata)


def of_open_project(context: AgentContextSnapshot) -> bool:
    """The conversation belongs to the project of the Selector window and goes with it to another file."""
    return context.source == "cv" or concerns_canvas(context)


def follows_selection(context: AgentContextSnapshot) -> bool:
    named = context.subject_id or "entrypoint" in context.metadata  # A hint is a subject even without an object.
    return context.metadata.get(SUBJECT_SOURCE, _NAMED if named else _SELECTION) == _SELECTION


def same_subject(first: AgentContextSnapshot, second: AgentContextSnapshot) -> bool:
    return ((first.source, first.subject_type, first.subject_id)
            == (second.source, second.subject_type, second.subject_id))


def selection_context(canvas) -> AgentContextSnapshot:
    """The context of a question about the current selection, or about the whole project without one."""
    return _with_selection(AgentContextSnapshot(source="selector", competence="canvas"), canvas)


def settle_subject(context: AgentContextSnapshot, canvas) -> AgentContextSnapshot:
    """Remember where the subject came from, and the project a named object belongs to."""
    metadata = dict(context.metadata)
    if follows_selection(context):
        metadata[SUBJECT_SOURCE] = _SELECTION
    else:
        metadata[SUBJECT_SOURCE] = _NAMED
        metadata.setdefault(_SUBJECT_PROJECT, _open_project(canvas))
    return replace(context, metadata=metadata)


def refresh_subject(context: AgentContextSnapshot, canvas, *, adopt_selection: bool = True) -> AgentContextSnapshot:
    """Bring the context up to date with Canvas; a named object is never replaced, only reported missing."""
    if follows_selection(context) and adopt_selection:
        return _with_selection(context, canvas)
    context = settle_subject(context, canvas)
    project = _open_project(canvas)
    metadata = dict(context.metadata)
    if not follows_selection(context):
        # Object ids repeat between projects, so the id alone does not identify the object.
        present = _same_project(metadata[_SUBJECT_PROJECT], project)
        if present:
            metadata[_SUBJECT_PROJECT] = project  # Save As moves the project together with the object.
            present = context.subject_type not in _KINDS or subject_object(canvas, context) is not None
        metadata.pop(SUBJECT_MISSING, None)
        if not present:
            metadata[SUBJECT_MISSING] = True
    return replace(context, project_path=project["path"], metadata=metadata)


def subject_object(canvas, context: AgentContextSnapshot):
    """The Canvas object behind the subject; for an image of a series, the frame that owns it."""
    kind, subject_id = context.subject_type, context.subject_id
    if kind == "image_series_entry":
        from screen_selector.selector.application.image_series_annotation_targets import (
            image_series_annotation_target_id,
        )
        return next((element for element in canvas.elements_cache.values() for entry in element.image_series
                     if subject_id in {image_series_annotation_target_id(element.id, entry),
                                       entry.cv_run_id, entry.image_path}), None)
    return getattr(canvas, _STORES[kind]).get(subject_id) if kind in _STORES else None


def saved_subject(store, canvas, *, origin: str) -> AgentContextSnapshot | None:
    """The object an earlier conversation was opened about, if its project is open."""
    saved = store.load_context_snapshots(limit=1)
    payload = dict(saved[-1].get("payload") or {}) if saved else {}
    metadata = dict(payload.get("metadata") or {})
    if metadata.get(SUBJECT_SOURCE) != _NAMED:
        return None
    known = dict(metadata.get(_SUBJECT_PROJECT) or {})
    if metadata.get("agent_workspace_origin") != origin:
        known.pop("generation", None)  # Another run of the program counts its projects anew.
    if not _same_project(known, _open_project(canvas)):
        return None
    return AgentContextSnapshot(
        source=str(payload.get("source") or ""), competence=str(payload.get("competence") or ""),
        subject_type=str(payload.get("subject_type") or ""), subject_id=str(payload.get("subject_id") or ""),
        project_path=str(payload.get("project_path") or ""),
        metadata={key: metadata[key] for key in _SAVED_METADATA if key in metadata})


def _with_selection(context, canvas):
    subject = getattr(canvas, "selection_subject", None)
    subject_id = str(getattr(subject, "id", "") or "")
    kind = str(getattr(getattr(subject, "kind", None), "value", "") or "") if subject_id else ""
    selected = getattr(canvas, "selection_set", ())
    element_ids = [item.id for item in selected if item.kind.value == "element"]
    if not selected and kind == "element":
        element_ids = [subject_id]
    return replace(context, subject_type=kind, subject_id=subject_id, project_path=_open_project(canvas)["path"],
                   metadata={**context.metadata, "selected_element_ids": element_ids, SUBJECT_SOURCE: _SELECTION})


def _open_project(canvas) -> dict:
    return {"path": str(getattr(canvas, "current_project_file_path", "") or ""),
            "generation": getattr(canvas, "_project_generation", None)}


def _same_project(known, current) -> bool:
    generation = known.get("generation")
    if generation is not None and generation == current["generation"]:
        return True
    path = str(known.get("path") or "")
    return bool(path) and os.path.normcase(path) == os.path.normcase(current["path"])
