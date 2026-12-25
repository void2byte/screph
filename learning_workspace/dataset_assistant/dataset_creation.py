"""Preview/apply submissions for empty Learning dataset creation."""

from dataclasses import dataclass
from hashlib import sha256
import json
from uuid import uuid4

from learning_data import (
    CLASSIFICATION_TASK_REF,
    DETECTION_TASK_REF,
    INSTANCE_SEGMENTATION_TASK_REF,
)

from ..workflows.datasets import create_empty_dataset


def _digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

TASK_REFS = (
    CLASSIFICATION_TASK_REF,
    DETECTION_TASK_REF,
    INSTANCE_SEGMENTATION_TASK_REF,
)


def _clean_text(value, field, limit):
    if not isinstance(value, str):
        raise ValueError(f"{field} must be text")
    value = value.strip()
    if not value or len(value) > limit:
        raise ValueError(f"Invalid {field}")
    return value


def _class_names(value):
    if not isinstance(value, (list, tuple)) or not 1 <= len(value) <= 32:
        raise ValueError("class_names must contain 1..32 classes")
    result = tuple(_clean_text(item, "class name", 160) for item in value)
    folded = tuple(item.casefold() for item in result)
    if len(set(folded)) != len(result):
        raise ValueError("class_names must be unique")
    return result


def _state(owner):
    workspace = owner.workspace
    if workspace.scope_root is not None and workspace._artifacts is None:
        raise ValueError("Learning workspace is unavailable")
    if owner.is_busy:
        raise ValueError("Finish the current dataset agent task first")
    locked = bool(workspace._training_data_locked())
    if locked:
        raise ValueError("Training data is locked")
    store = workspace.current_store
    return {
        "scope_identity": workspace._project_scope_identity(),
        "scope": str(workspace.scope_root),
        "current_dataset_id": store.draft_id if store else None,
        "current_revision": store.revision if store else None,
        "training_locked": False,
    }


@dataclass(frozen=True)
class DatasetCreationSubmission:
    arguments_digest: str
    state: dict
    name: str
    description: str
    task_ref: str
    class_names: tuple[str, ...]


class DatasetCreationSubmissions:
    def __init__(self, controller):
        self.controller = controller
        self._prepared = {}

    def describe(self):
        state = _state(self.controller)
        return {
            "revision": _digest(state),
            "current_dataset_id": state["current_dataset_id"],
            "current_revision": state["current_revision"],
            "task_refs": list(TASK_REFS),
            "max_classes": 32,
            "images_attached": False,
        }

    def prepare(self, arguments):
        owner = self.controller
        state = _state(owner)
        if arguments.get("expected_revision") != _digest(state):
            raise ValueError("Learning scope changed; read the creation target again")
        task_ref = arguments.get("task_ref")
        if task_ref not in TASK_REFS:
            raise ValueError("Unsupported image-learning task")
        name = _clean_text(arguments.get("name"), "name", 160)
        description = arguments.get("description", "")
        if not isinstance(description, str) or len(description) > 4000:
            raise ValueError("Invalid description")
        classes = _class_names(arguments.get("class_names"))
        token = uuid4().hex
        self._prepared[token] = DatasetCreationSubmission(
            _digest(arguments), state, name, description.strip(), task_ref, classes
        )
        while len(self._prepared) > 8:
            self._prepared.pop(next(iter(self._prepared)))
        return token, {
            "task_ref": task_ref,
            "name": name,
            "description": description.strip(),
            "class_names": list(classes),
            "images_attached": False,
            "will_open_canvas_sample": False,
        }

    def discard(self, token):
        self._prepared.pop(token, None)

    def apply(self, token, arguments):
        submission = self._prepared.pop(token, None)
        if submission is None or submission.arguments_digest != _digest(arguments):
            raise ValueError("The dataset creation preview expired or changed")
        current = _state(self.controller)
        if current != submission.state:
            raise ValueError("Learning scope or current dataset changed after preview")
        self.controller.workspace._ensure_project_scope(open_canvas_sample=False)
        path, dataset_id, revision, classes = create_empty_dataset(
            self.controller.workspace,
            name=submission.name,
            description=submission.description,
            task_ref=submission.task_ref,
            class_names=submission.class_names,
            open_canvas_sample=False,
        )
        self.controller.workspace._refresh_dataset_choices(
            preferred_path=path, open_canvas_sample=False
        )
        return {
            "dataset_id": dataset_id,
            "revision": revision,
            "task_ref": submission.task_ref,
            "classes": [
                {"class_id": item.class_id, "name": item.name} for item in classes
            ],
        }

    def clear(self):
        self._prepared.clear()
