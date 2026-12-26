"""Selector-owned, in-memory authority carried across voice/Qt delivery."""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
import uuid
import weakref

from screen_selector.selector.application.annotation_targets import encode_annotation_target_ref, parse_annotation_target_ref
from screen_selector.selector.application.image_series_annotation_targets import image_series_annotation_target_id


class VoiceAnnotationSessionKind(str, Enum):
    ANNOTATION = "annotation"
    AGENT_TASK = "agent_task"
    TEXT_INPUT = "text_input"


@dataclass(frozen=True, eq=False)
class VoiceProjectAuthority:
    canvas: object = field(repr=False)
    data_manager: object = field(repr=False)
    project_id: str
    generation: int

    @classmethod
    def capture(cls, window):
        canvas = window.canvas_controller
        manager = canvas.data_manager
        project_id = manager.current_project_id
        generation = canvas._project_generation
        if not isinstance(project_id, str) or not project_id or type(generation) is not int:
            raise ValueError("selector_voice_project_identity_missing")
        return cls(canvas, manager, project_id, generation)

    def is_current(self, window) -> bool:
        try:
            canvas = window.canvas_controller
            return (
                not getattr(window, "_selector_close_accepted", False)
                and canvas is self.canvas and canvas.data_manager is self.data_manager
                and self.data_manager.current_project_id == self.project_id
                and type(canvas._project_generation) is int
                and canvas._project_generation == self.generation
            )
        except (AttributeError, RuntimeError):
            return False


def _target_objects(canvas, kind: str, target_id: str) -> tuple:
    maps = {"element": canvas.elements_map, "feature": canvas.features_map,
            "feature_match": canvas.feature_matches_map, "edge": canvas.edges_map}
    if kind in maps:
        target = maps[kind].get(target_id)
        return () if target is None else (target,)
    objects = []
    for element in canvas.elements_map.values():
        entries = []
        for entry in element.image_series:
            if kind == "image_series_entry" and image_series_annotation_target_id(element.id, entry) == target_id:
                entries.append(entry)
            elif kind == "cv_run" and str(entry.cv_run_id or "").strip() == target_id:
                entries.append(entry)
        if entries:
            objects.extend((element, *entries))
    if kind == "image_series_entry" and len(objects) != 2:
        return ()
    return tuple(objects)


@dataclass(frozen=True, eq=False)
class VoiceAnnotationTarget:
    project: VoiceProjectAuthority
    kind: str
    target_id: str
    objects: tuple = field(repr=False)

    @classmethod
    def capture(cls, window, kind: str, target_id: str):
        if kind not in {"element", "feature", "feature_match", "edge", "image_series_entry", "cv_run"}:
            raise ValueError("selector_voice_target_kind_invalid")
        project = VoiceProjectAuthority.capture(window)
        objects = _target_objects(project.canvas, kind, str(target_id))
        if not objects:
            raise ValueError("selector_voice_target_missing")
        return cls(project, kind, str(target_id), objects)

    @classmethod
    def from_selection(cls, window, identifier: str):
        ref = parse_annotation_target_ref(identifier)
        if ref is not None:
            return cls.capture(window, ref.target_kind, ref.target_id)
        if str(identifier).startswith("imgseries_"):
            return cls.capture(window, "image_series_entry", str(identifier))
        canvas = window.canvas_controller
        kinds = [kind for kind in ("element", "feature", "feature_match")
                 if _target_objects(canvas, kind, str(identifier))]
        if len(kinds) != 1:
            raise ValueError("selector_voice_target_ambiguous")
        return cls.capture(window, kinds[0], str(identifier))

    @property
    def ref(self) -> str:
        return encode_annotation_target_ref(self.kind, self.target_id)

    @property
    def description(self) -> str:
        if self.kind == "image_series_entry":
            return str(self.objects[1].annotation or "")
        if self.kind == "edge":
            return str(self.objects[0].description or "")
        if self.kind == "cv_run":
            for entry in self.objects:
                if str(getattr(entry, "cv_run_id", "") or "").strip() != self.target_id:
                    continue
                metadata = getattr(entry, "cv_metadata", {}) or {}
                if not isinstance(metadata, dict):
                    continue
                note = str(metadata.get("human_note") or metadata.get("run_human_note") or "").strip()
                if note:
                    return note
            return ""
        return str(self.objects[0].description_human or "")

    def is_current(self, window) -> bool:
        if not self.project.is_current(window):
            return False
        try:
            current = _target_objects(self.project.canvas, self.kind, self.target_id)
            return len(current) == len(self.objects) and all(a is b for a, b in zip(current, self.objects))
        except (AttributeError, RuntimeError):
            return False


@dataclass(frozen=True, eq=False)
class VoiceEditorTarget:
    editor_ref: weakref.ReferenceType = field(repr=False)
    initial_text: str = field(repr=False)


@dataclass(frozen=True, eq=False)
class VoiceRequest:
    request_id: str
    project: VoiceProjectAuthority
    kind: VoiceAnnotationSessionKind
    target: VoiceAnnotationTarget | None = None
    consumer_context: object = field(default=None, repr=False)
    review_message: bool = False  # a chat can send from the recorder, unlike an ordinary text editor

    @classmethod
    def create(cls, window, kind, *, target=None, consumer_context=None, review_message=False):
        project = target.project if target is not None else VoiceProjectAuthority.capture(window)
        return cls(uuid.uuid4().hex, project, kind, target, consumer_context, review_message)

    def is_current(self, window) -> bool:
        return self.project.is_current(window) and (self.target is None or self.target.is_current(window))


@dataclass(frozen=True, eq=False)
class VoiceDelivery:
    request: VoiceRequest
    text: str = field(repr=False)
    send: bool = False  # explicit checkmark, never a recovered transcript

    def is_current(self, window) -> bool:
        return self.request.is_current(window)
