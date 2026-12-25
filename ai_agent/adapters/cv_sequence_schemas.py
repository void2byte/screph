"""Finite tools for the existing Sequence and temporal execution owners."""

from PySide6.QtCore import QCoreApplication

from ..contracts import ActionRiskLevel, ActionSpec


SEQUENCE_PREFIX = "cv.sequence."
SEQUENCE_MUTATIONS = frozenset({
    SEQUENCE_PREFIX + name for name in
    ("select_method", "configure", "select_frame", "select_range", "publish_recipe", "run", "cancel",
     "select_run", "pin_baseline", "clear_baseline", "save_experiment", "prepare_replay_program", "cancel_replay",
     "verify_source", "cancel_source_verification")
})
_EMPTY = {"type": "object", "properties": {}, "additionalProperties": False}
_REV = {"type": "string", "pattern": "^[a-f0-9]{64}$"}
_KEY = {"type": "string", "minLength": 1, "maxLength": 256}
_FRAME = {"type": "integer", "minimum": 0, "maximum": 10000000}
_JOB = {"type": "string", "pattern": "^[a-f0-9]{32}$"}


def _schema(properties, *required):
    return {"type": "object", "additionalProperties": False,
            "properties": properties, "required": list(required)}


def sequence_specs():
    rows = (
        ("inspect", "Inspect sequence source, range, recipe and runs", _EMPTY),
        ("list_methods", "Read temporal methods and exact parameter contracts", _EMPTY),
        ("verify_source", "Verify a local sequence source before its original run",
         _schema({"asset_id": _KEY, "expected_revision": _REV}, "asset_id", "expected_revision")),
        ("source_verification_status", "Read local source verification status",
         _schema({"job_id": _JOB}, "job_id")),
        ("cancel_source_verification", "Cancel this Agent-owned source verification",
         _schema({"job_id": _JOB}, "job_id")),
        ("select_run", "Select a run visible in the current sequence context",
         _schema({"runtime_run_id": _KEY, "expected_revision": _REV}, "runtime_run_id", "expected_revision")),
        ("pin_baseline", "Pin the selected completed run as an exploratory baseline",
         _schema({"expected_revision": _REV}, "expected_revision")),
        ("clear_baseline", "Clear the exploratory baseline",
         _schema({"expected_revision": _REV}, "expected_revision")),
        ("read_comparison", "Read the owner's exact selected pair or window comparison", _EMPTY),
        ("save_experiment", "Save a ready exact-input exploratory experiment, without qualification",
         _schema({"expected_revision": _REV}, "expected_revision")),
        ("read_experiments", "Read bounded saved exploratory experiments",
         _schema({"limit": {"type": "integer", "minimum": 1, "maximum": 16}})),
        ("read_qualification", "Read existing owner qualification evidence, without evaluating it",
         _schema({"experiment_id": _KEY}, "experiment_id")),
        ("inspect_frame", "Inspect an explicitly attached sequence frame",
         _schema({"image_id": _KEY}, "image_id")),
        ("select_method", "Select and bind a sequence method",
         _schema({"provider_id": _KEY, "expected_revision": _REV}, "provider_id", "expected_revision")),
        ("configure", "Configure the bound sequence method",
         _schema({"expected_revision": _REV,
                  "patch": {"type": "object", "maxProperties": 24,
                            "propertyNames": {"pattern": "^[a-z][a-z0-9_]{0,79}$"},
                            "additionalProperties": {"type": ["number", "boolean"]}},
                  "seed_image_id": _KEY,
                  "seed_bbox": {"type": "array", "minItems": 4, "maxItems": 4,
                                "items": {"type": "number", "minimum": 0, "maximum": 100000}},
                  "stride": {"type": "integer", "minimum": 1, "maximum": 100},
                  "direction": {"enum": ["forward", "backward"]}}, "expected_revision")),
        ("select_frame", "Move the sequence playhead and linked selection",
         _schema({"frame_index": _FRAME, "expected_revision": _REV}, "frame_index", "expected_revision")),
        ("select_range", "Select the local CV execution range",
         _schema({"start_frame": _FRAME, "end_frame": _FRAME, "anchor_frame": _FRAME,
                  "expected_revision": _REV}, "start_frame", "end_frame", "anchor_frame", "expected_revision")),
        ("publish_recipe", "Save the authored editable CV recipe for sequence execution",
         _schema({"recipe_kind": {"enum": ["linear_pipeline", "temporal_graph"]},
                  "name": {"type": "string", "minLength": 1, "maxLength": 80,
                           "pattern": "^[^/\\\\]+$"},
                  "expected_revision": _REV, "expected_workflow_revision": _REV},
                 "recipe_kind", "name", "expected_revision", "expected_workflow_revision")),
        ("run", "Run the exact bound sequence recipe through its owner",
         _schema({"expected_revision": _REV}, "expected_revision")),
        ("run_status", "Read sequence publication status",
         _schema({"job_id": _JOB}, "job_id")),
        ("prepare_replay_program", "Prepare an offline replay program for an owned completed run",
         _schema({"job_id": _JOB, "expected_revision": _REV}, "job_id", "expected_revision")),
        ("replay_status", "Read offline replay program publication status",
         _schema({"job_id": _JOB}, "job_id")),
        ("cancel_replay", "Cancel this Agent-owned replay program preparation",
         _schema({"job_id": _JOB}, "job_id")),
        ("read_observations", "Read bounded typed temporal results and coordinates",
         _schema({"job_id": _JOB, "start_frame": _FRAME, "end_frame": _FRAME,
                  "output_kind": _KEY}, "job_id", "start_frame", "end_frame")),
        ("cancel", "Cancel this Agent-owned sequence run",
         _schema({"job_id": _JOB}, "job_id")),
    )
    summary = (
        "Uses the existing editable Sequence/Capture/CV owners. Read inspect before mutations; "
        "expected_revision binds project, source, range, playhead, selection and recipe. "
        "Select the execution range before select_method and configure. Changing the range invalidates the "
        "existing authoring binding; bind the method and configure again for the current range before run. "
        "For replay, read inspect.source_assets and verify_source for each unverified supported local asset. "
        "Wait for source_verification_status completed before the original run; verification hashes locally "
        "and does not transmit files. A completed run without a frozen catalog cannot be repaired by hashing later. "
        "Sequence images require exact per-turn attachment consent; inspect_frame cannot read other pixels. "
        "Seed boxes use source_image_px and an attached first-frame image ID. Local execution may process "
        "the selected range; it does not transmit all frames. Pipeline authoring uses cv.create_pipeline_draft; "
        "graph authoring uses cv.create_graph_draft with execution_family=temporal, then publish_recipe. "
        "A run launch is not completed publication. Read run_status and typed read_observations (at most 64 frames). "
        "Completed runs with a verified immutable source catalog can prepare_replay_program. Wait for replay_status; "
        "preparation is not program execution or Code-agent completion. Baseline comparisons and saved experiments are exploratory, not qualification. "
        "Linear pipelines are independent-frame recipes, not stateful tracking. No provider fallback or installation."
    )
    return tuple(ActionSpec(
        kind=SEQUENCE_PREFIX + name, competence="cv", adapter_key="cv",
        title=QCoreApplication.translate("AgentSequence", title), summary=summary,
        input_schema=schema,
        risk_level=ActionRiskLevel.MEDIUM if SEQUENCE_PREFIX + name in SEQUENCE_MUTATIONS else ActionRiskLevel.READ_ONLY,
        permission_required=SEQUENCE_PREFIX + name in SEQUENCE_MUTATIONS,
    ) for name, title, schema in rows)
