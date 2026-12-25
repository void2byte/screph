"""Bounded metadata projections made during existing owner refresh, never hover."""

from feedback.learning_entity_policy import SCHEMA, TASKS, learning_entity_identity


def annotation_data(draft_id, revision, item, task_ref):
    classification = task_ref == TASKS[0]
    data = {"draft_id": draft_id, "draft_revision": revision,
        "task_ref": task_ref, "sample_id": item.sample_id,
        "annotation_id": item.sample_id if classification else getattr(item, "object_id", getattr(item, "instance_id", "")),
        "class_id": item.state.label_id if classification else item.class_id,
        "annotation_revision": None if classification else getattr(item, "geometry_revision", getattr(item, "mask_revision", None)),
        "revision_scope": "displayed"}
    learning_entity_identity({"schema": SCHEMA, "source": "selection", "entity_kind": "annotation", "data": data})
    return data


def run_data(summary):
    return {"run_id": summary.run_id, "run_revision": summary.run_revision,
        "attempt_id": summary.attempt_id, "attempt_revision": summary.attempt_revision,
        "attempt_number": summary.attempt_number, "state": summary.state, "task_ref": summary.task_ref}


def current_run_data(snapshot, task_ref):
    return {"run_id": snapshot.run_id, "run_revision": snapshot.run_revision,
        "attempt_id": snapshot.attempt_id, "attempt_revision": snapshot.attempt_revision,
        "attempt_number": snapshot.attempt_number, "state": snapshot.run_state.value, "task_ref": task_ref}
