"""One-shot task preparation shared by the Learning UI and agent tools."""

from collections import OrderedDict
from dataclasses import dataclass
from hashlib import sha256
import json
from uuid import uuid4

from learning_data.assistant_annotation.plan import (
    freeze_annotation_plan,
    require_plan_current,
)
from llm.core.profiles import LLMProfileService
from llm.core.task_models import discover_task_models, freeze_task_profile

from .timeline import capture_revision, freeze_timeline_input


def _digest(value):
    return sha256(
        json.dumps(
            value, sort_keys=True, allow_nan=False, separators=(",", ":")
        ).encode()
    ).hexdigest()


@dataclass(frozen=True)
class AnnotationSubmission:
    arguments_digest: str
    context: str
    plan: object
    selection: object
    profile: object
    prompt: str
    shape: str
    timeline: object = None


class DatasetTaskSubmissions:
    def __init__(self, controller):
        self.controller = controller
        self._prepared = OrderedDict()
        from .dataset_creation import DatasetCreationSubmissions
        self.creation = DatasetCreationSubmissions(controller)

    @property
    def capture(self):
        return getattr(
            self.controller.workspace._main_window, "screen_capture_widget", None
        )

    def revision(self):
        return _digest(self.controller._context_revision())

    def describe(self):
        owner = self.controller
        owner._require_dataset()  # Metadata reads call no model and transmit no images.
        store = owner.workspace.current_store
        profiles = LLMProfileService(owner.workspace._settings_manager)
        configured = discover_task_models(profiles).models
        models = {
            (item.profile_id, item.model_id): item
            for item in (*configured, *owner._models)
        }
        owner._models = tuple(models.values())
        capture = self.capture
        timeline = None
        if capture is not None:
            timeline = {
                "frame_count": capture.get_frame_count(),
                "recording": bool(capture.is_recording()),
                "revision": _digest(capture_revision(capture)),
                "selected_ranges": [
                    list(row) for row in capture.get_selected_timeline_frame_ranges()
                ],
            }
        return {
            "revision": self.revision(),
            "dataset_id": store.draft_id,
            "dataset_name": store.summary().name,
            "task_ref": store.summary().task_ref,
            "classes": [
                {"class_id": item.class_id, "name": item.name}
                for item in store.list_classes()
            ],
            "models": [
                {
                    "profile_id": item.profile_id,
                    "model_id": item.model_id,
                    "label": item.label,
                }
                for item in owner._models
                if item.accepts_images
            ],
            "timeline": timeline,
            "busy": owner.is_busy,
            "review": "Only human-selected positive results enter the dataset; labels need review.",
        }

    def prepare(self, arguments):
        owner = self.controller
        owner._require_available("annotation")
        if owner.is_busy:
            raise ValueError("Finish or close the current dataset agent task first")
        if arguments.get("expected_revision") != self.revision():
            raise ValueError(
                "Dataset or timeline changed; read the annotation target again"
            )
        source = arguments.get("source")
        if source not in {"dataset", "timeline"} or arguments.get("shape") not in {
            "rect",
            "ellipse",
            "polygon",
        }:
            raise ValueError("Choose the source and region shape explicitly")
        prompt = arguments.get("instructions", "")
        if not isinstance(prompt, str) or len(prompt) > 4000:
            raise ValueError("Annotation instructions must be at most 4000 characters")
        selection = next(
            (
                row
                for row in owner._models
                if row.profile_id == arguments.get("profile_id")
                and row.model_id == arguments.get("model_id")
                and row.accepts_images
            ),
            None,
        )
        if selection is None:
            raise ValueError("Read and select an available image-input model first")
        profiles = LLMProfileService(owner.workspace._settings_manager)
        profile = freeze_task_profile(profiles, selection, operation="annotation")
        plan = freeze_annotation_plan(
            owner.workspace.current_store,
            arguments.get("class_ids", ()),
            include_samples=source == "dataset",
        )
        timeline = (
            freeze_timeline_input(
                self.capture, arguments.get("ranges", ()), arguments.get("stride", 1)
            )
            if source == "timeline"
            else None
        )
        if timeline and arguments.get("source_revision") != _digest(timeline.revision):
            raise ValueError("Capture changed; read its source revision again")
        count = timeline.frame_count if timeline else len(plan.samples)
        if not count:
            raise ValueError("There are no unannotated images in this source")
        token = uuid4().hex
        self._prepared[token] = AnnotationSubmission(
            _digest(arguments),
            owner._context_revision(),
            plan,
            selection,
            profile,
            prompt,
            arguments["shape"],
            timeline,
        )
        while len(self._prepared) > 8:
            self._prepared.popitem(last=False)
        return token, {
            "source": source,
            "image_count": count,
            "ranges": [list(row) for row in timeline.ranges] if timeline else [],
            "stride": timeline.stride if timeline else 1,
            "dataset_id": plan.draft_id,
            "dataset_name": owner.workspace.current_store.summary().name,
            "classes": [item.name for item in plan.classes],
            "example_count": len(plan.examples),
            "model": selection.label,
            "profile_id": selection.profile_id,
            "model_id": selection.model_id,
            "shape": arguments["shape"],
            "sends_full_images": True,
            "dataset_changes": "Only after human review of the returned image proposals",
        }

    def discard(self, token):
        self._prepared.pop(token, None)
        self.creation.discard(token)

    def apply(self, token, arguments):
        submission = self._prepared.pop(token, None)
        if submission is None or submission.arguments_digest != _digest(arguments):
            raise ValueError("The annotation preview expired or its arguments changed")
        owner = self.controller
        owner._require_available("annotation")
        if owner._context_revision() != submission.context:
            raise ValueError("The destination dataset changed after preview")
        require_plan_current(owner.workspace.current_store, submission.plan)
        profiles = LLMProfileService(owner.workspace._settings_manager)
        if profiles.get_profile(submission.profile.id) != submission.profile:
            raise ValueError("The selected connection changed after preview")
        if (
            submission.timeline
            and capture_revision(self.capture) != submission.timeline.revision
        ):
            raise ValueError("Capture changed after preview")
        owner.launch_annotation(submission)
        return owner.task_status(owner._job_id)

    def clear(self):
        self._prepared.clear()
        self.creation.clear()
