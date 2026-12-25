"""Learning entity wire metadata is bounded and identical on both trust edges."""

from copy import deepcopy
import runpy
from pathlib import Path

import pytest

from feedback.learning_entity_policy import learning_entity_identity, validate_learning_entity_metadata, TASKS


def properties(kind):
    data = {
        "annotation": {"draft_id": "dataset:one", "draft_revision": 4, "task_ref": TASKS[1],
            "sample_id": "sample:one", "annotation_id": "object:one", "class_id": "class:one",
            "annotation_revision": 2, "revision_scope": "displayed"},
        "dataset_version": {"dataset_id": "dataset:one", "version_id": "dataset-version:one",
            "version_digest": "sha256:" + "a" * 64, "task_ref": TASKS[1]},
        "training_run": {"run_id": "run:one", "run_revision": 5, "attempt_id": "attempt:one",
            "attempt_revision": 3, "attempt_number": 1, "state": "running", "task_ref": TASKS[1]},
    }[kind]
    return {"schema": "learning-entity-feedback.v1", "source": "selection", "entity_kind": kind, "data": data}


def item_for(props):
    key, revision = learning_entity_identity(props)
    return {"target": {"kind": "domain", "owner": "learning", "project_id": "project-1", "key": key, "revision": revision},
            "level": "domain", "status": "ready"}


@pytest.fixture(params=["desktop", "server"])
def validators(request):
    if request.param == "desktop":
        return (validate_learning_entity_metadata,)
    backend = Path(__file__).parents[1] / "WebSite/src/user_management/profile_support/context_learning_entity_policy.py"
    if not backend.is_file():
        pytest.skip("the website backend is not part of this copy")
    return (runpy.run_path(str(backend))["validate_learning_entity_metadata"],)


@pytest.mark.parametrize("kind", ["annotation", "dataset_version", "training_run"])
def test_native_identity_and_revision_are_exact_on_both_boundaries(validators, kind):
    props = properties(kind)
    item = item_for(props)
    for validate in validators:
        validate(item, props)
        wrong = deepcopy(item)
        wrong["target"]["revision"] = "latest"
        with pytest.raises(ValueError):
            validate(wrong, props)


@pytest.mark.parametrize("kind,field,bad", [
    ("annotation", "annotation_id", "C:/private/annotation"),
    ("annotation", "class_id", "Private class name"),
    ("annotation", "draft_revision", True),
    ("annotation", "annotation_revision", -1),
    ("dataset_version", "version_digest", "sha256:" + "A" * 64),
    ("dataset_version", "version_id", "dataset-version:../private"),
    ("training_run", "run_revision", None),
    ("training_run", "attempt_revision", True),
    ("training_run", "attempt_id", "attempt:private/file"),
    ("training_run", "state", "unknown"),
])
def test_invalid_revisions_and_private_identity_are_rejected(validators, kind, field, bad):
    props = properties(kind)
    item = item_for(props)
    props["data"][field] = bad
    for validate in validators:
        with pytest.raises(ValueError):
            validate(item, props)


def test_annotation_kind_uses_native_sample_label_or_mask_revision_without_pixels(validators):
    props = properties("annotation")
    props["data"].update(task_ref=TASKS[0], annotation_id="sample:one", annotation_revision=None)
    for validate in validators:
        validate(item_for(props), props)
    props["data"].update(task_ref=TASKS[2], annotation_id="instance:one", annotation_revision=3)
    for validate in validators:
        validate(item_for(props), props)
        with pytest.raises(ValueError):
            validate(item_for(props), {**props, "points": []})
