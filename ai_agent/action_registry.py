"""Allowlisted agent action registry."""

from __future__ import annotations
from dataclasses import replace
from PySide6.QtCore import QCoreApplication

from .contracts import ActionRiskLevel, ActionSpec


class AgentActionRegistry:
    def __init__(self) -> None:
        self._actions: dict[str, ActionSpec] = {}

    def register(self, spec: ActionSpec) -> ActionSpec:
        if spec.kind in self._actions:
            raise ValueError(f"Duplicate agent action kind: {spec.kind}")
        self._actions[spec.kind] = spec
        return spec

    def get(self, kind: str) -> ActionSpec | None:
        return self._actions.get(str(kind or "").strip())

    def specs(self) -> tuple[ActionSpec, ...]:
        return tuple(self._actions.values())

    def replace_owner_specs(self, adapter_key: str, specs: tuple[ActionSpec, ...]) -> None:
        """Atomically publish one explicit owner's finite, session-bound surface."""
        proposed = {spec.kind: spec for spec in specs}
        if len(proposed) != len(specs) or any(spec.adapter_key != adapter_key for spec in specs):
            raise ValueError("agent.invalid_owner_catalog")
        retained = {kind: spec for kind, spec in self._actions.items() if spec.adapter_key != adapter_key}
        if retained.keys() & proposed.keys():
            raise ValueError("agent.owner_catalog_collision")
        self._actions = {**retained, **proposed}


def build_default_action_registry() -> AgentActionRegistry:
    from .adapters.selector_commands import selector_command_specs
    from .adapters.canvas_regions import canvas_region_specs
    from .adapters.canvas_crops import canvas_crop_specs
    from .adapters.canvas_geometry import canvas_geometry_specs
    from .adapters.canvas_markup_transfer import canvas_markup_transfer_specs
    from .adapters.canvas_annotations import canvas_annotation_specs
    from .adapters.dialogs import dialog_specs
    from .adapters.canvas_history import canvas_history_specs
    from .adapters.image_edit import image_edit_specs
    from .adapters.screen_snip import screen_snip_specs
    from .adapters.action_recording import action_recording_specs
    from .adapters.canvas_features import canvas_feature_specs
    from .adapters.canvas_relations import canvas_relation_specs
    from .adapters.canvas_project_map import canvas_project_map_specs
    from .adapters.learning_datasets import dataset_annotation_specs
    from .adapters.cv_auto_tune import auto_tune_specs
    from .adapters.cv_workflow import cv_workflow_specs
    from .adapters.cv_reference_image import cv_reference_image_specs
    from .adapters.cv_sequence_schemas import sequence_specs
    from .adapters.cv_workflow_schemas import cv_workflow_input_schemas
    from .adapters.project_workflow import project_workflow_specs
    from .adapters.project_target import project_target_specs
    from .adapters.run_inspection_schemas import run_inspection_specs
    from .adapters.workspace_presentation import workspace_presentation_specs
    from .adapters.learning_workspace import learning_workspace_specs
    from .adapters.workspace_drafts import workspace_draft_specs
    from .adapters.chat_coordination import chat_coordination_specs
    from .adapters.cv_current_publication import cv_current_publication_specs
    from .adapters.user_input import user_input_specs
    from .adapters.timeline_authoring import timeline_authoring_specs
    from .adapters.demonstrations import demonstration_specs
    from .adapters.application_surfaces import application_surface_specs
    from .adapters.application_program_mode import application_program_mode_specs
    from .adapters.plugins import plugin_authoring_specs
    from .adapters.plugin_diagnostics import plugin_diagnostics_specs
    from .adapters.editor_documents_schemas import editor_document_specs
    from .adapters.capture_schemas import capture_export_specs
    from .adapters.owner_input_schemas import owner_input_schemas
    from .tool_schemas import CONFIRMED_DOMAIN_TOOLS, NAVIGATION_DOMAIN_TOOLS, domain_input_schema

    registry = AgentActionRegistry()
    workflow_schemas = cv_workflow_input_schemas()
    owner_schemas = owner_input_schemas()
    for spec in (*_DEFAULT_ACTION_SPECS, *selector_command_specs(), *canvas_region_specs(),
                 *canvas_crop_specs(), *canvas_geometry_specs(), *canvas_annotation_specs(), *canvas_feature_specs(),
                 *canvas_relation_specs(), *canvas_project_map_specs(), *dataset_annotation_specs(), *auto_tune_specs(),
                 *cv_workflow_specs(), *cv_reference_image_specs(), *sequence_specs(), *project_workflow_specs(), *user_input_specs(),
                 *timeline_authoring_specs(), *demonstration_specs(), *application_surface_specs(),
                 *editor_document_specs(), *application_program_mode_specs(), *plugin_authoring_specs(),
                 *capture_export_specs(), *plugin_diagnostics_specs(), *canvas_history_specs(),
                 *project_target_specs(), *run_inspection_specs(), *workspace_presentation_specs(),
                 *learning_workspace_specs(), *workspace_draft_specs(), *cv_current_publication_specs(),
                 *chat_coordination_specs(), *dialog_specs(), *image_edit_specs(),
                 *canvas_markup_transfer_specs(), *screen_snip_specs(), *action_recording_specs()):
        if spec.kind in workflow_schemas:
            spec = replace(spec, input_schema=workflow_schemas[spec.kind])
        schema = domain_input_schema(spec.kind)
        if schema is not None:
            confirmed = spec.kind in CONFIRMED_DOMAIN_TOOLS
            expected_risk = (ActionRiskLevel.MEDIUM if confirmed else
                             ActionRiskLevel.LOW if spec.kind in NAVIGATION_DOMAIN_TOOLS else
                             ActionRiskLevel.READ_ONLY)
            if spec.risk_level != expected_risk or (confirmed and not spec.permission_required):
                raise ValueError(f"Domain tool catalog has inconsistent confirmation policy: {spec.kind}")
            spec = replace(spec, input_schema=schema)
        if spec.input_schema is None and spec.kind in owner_schemas:
            schema = owner_schemas[spec.kind]
            # The finite wire contract replaces old parser-only arguments.
            # Host-owned objects/revisions must not remain required model input.
            spec = replace(spec, input_schema=schema,
                           required_input_keys=tuple(schema.get("required", ())),
                           input_aliases={})
        registry.register(spec)
    unknown = owner_schemas.keys() - {spec.kind for spec in registry.specs()}
    if unknown:
        raise ValueError(f"Owner schemas refer to unregistered actions: {sorted(unknown)}")
    return registry


_DEFAULT_ACTION_SPECS: tuple[ActionSpec, ...] = (
    ActionSpec(
        kind="cv.open_practice", competence="cv", title="Open guided CV practice",
        summary="Propose the known ROI/Edges exercise. User confirmation only opens help; no sample import or document edits. Read cv.explain_current_state for availability and progress.",
        risk_level=ActionRiskLevel.MEDIUM, permission_required=True,
        required_input_keys=("guide_id",),
    ),
    ActionSpec(
        kind="cv.explain_current_state",
        competence="cv",
        title="Explain current CV state",
    ),
    ActionSpec(
        kind="cv.explain_method",
        competence="cv",
        title="Explain current CV method",
    ),
    ActionSpec(
        kind="cv.explain_pipeline",
        competence="cv",
        title="Explain current CV pipeline",
    ),
    ActionSpec(
        kind="cv.validate_pipeline",
        competence="cv",
        title="Validate current CV pipeline",
    ),
    ActionSpec(
        kind="cv.explain_graph_validation",
        competence="cv",
        title="Explain current CV graph validation",
    ),
    ActionSpec(
        kind="cv.summarize_runtime_trace",
        competence="cv",
        title="Summarize current CV execution trace",
    ),
    ActionSpec(
        kind="cv.explain_node_payload",
        competence="cv",
        title="Explain CV graph node payload",
        required_input_keys=("node_id",),
    ),
    ActionSpec(
        kind="cv.explain_edge_payload",
        competence="cv",
        title="Explain CV graph edge payload",
        required_input_keys=("edge_id",),
    ),
    ActionSpec(
        kind="cv.inspect_graph",
        competence="cv",
        title="Inspect current CV graph structure",
    ),
    ActionSpec(
        kind="cv.explain_result_artifacts",
        competence="cv",
        title="Explain CV result artifacts",
    ),
    ActionSpec(
        kind="cv.list_snippets",
        competence="cv",
        title="List processing graph snippets",
    ),
    ActionSpec(
        kind="cv.suggest_method",
        competence="cv",
        title="Suggest CV method",
    ),
    ActionSpec(
        kind="cv.compare_methods",
        competence="cv",
        title="Compare CV methods",
        required_input_keys=("methods",),
    ),
    ActionSpec(
        kind="cv.preview_auto_tune",
        competence="cv",
        title="Preview CV AutoTune suggestion",
    ),
    ActionSpec(
        kind="cv.create_pipeline_draft",
        competence="cv",
        title="Create CV pipeline draft",
        risk_level=ActionRiskLevel.MEDIUM,
        permission_required=True,
        required_input_keys=("steps",),
    ),
    ActionSpec(
        kind="cv.patch_pipeline_spec",
        competence="cv",
        title="Patch current CV pipeline spec",
        summary="Before publish_code, read cv.describe_operation(category='step', key='python_code') for the source entrypoint and data contract.",
        risk_level=ActionRiskLevel.MEDIUM,
        permission_required=True,
        required_input_keys=("operations",),
    ),
    ActionSpec(
        kind="cv.review_pipeline_code", competence="cv",
        title="Review published CV code",
        summary="Authorize the exact published source and data contract for one step_id (linear) or node_id (graph) before local execution. The host applies the selected permission profile; model parameters cannot grant trust.",
        risk_level=ActionRiskLevel.HIGH, permission_required=True,
        required_input_keys=("source_digest", "source_contract_digest"),
    ),
    ActionSpec(
        kind="cv.repair_graph",
        competence="cv",
        title="Repair current CV graph",
        risk_level=ActionRiskLevel.MEDIUM,
        permission_required=True,
    ),
    ActionSpec(
        kind="cv.create_graph_draft",
        competence="cv",
        title="Create CV graph draft",
        risk_level=ActionRiskLevel.MEDIUM,
        permission_required=True,
        required_input_keys=("nodes",),
    ),
    ActionSpec(
        kind="cv.patch_graph_spec",
        competence="cv",
        title="Patch current CV graph spec",
        summary="Use insert_node with edge_id and input_port_key/output_port_key on the new node. "
                "Set input_order on connect or move_edge to order a list. Edit nested bodies using patch_definition "
                "with node_id, expected_revision and operations. Use update_node for arguments. "
                "For a python_code node read cv.describe_operation(category='node', key='python_code'). Use publish_code with node_id, expected_source_revision (0 for a new node) and source. Connect the declared ports in the same batch, then request cv.review_pipeline_code separately.",
        risk_level=ActionRiskLevel.MEDIUM,
        permission_required=True,
        required_input_keys=("operations",),
    ),
    ActionSpec(
        kind="cv.insert_snippet",
        competence="cv",
        title="Insert processing graph snippet",
        risk_level=ActionRiskLevel.MEDIUM,
        permission_required=True,
        required_input_keys=("snippet_id",),
    ),
    ActionSpec(
        kind="cv.save_snippet",
        competence="cv",
        title="Save current processing graph as user snippet",
        risk_level=ActionRiskLevel.MEDIUM,
        permission_required=True,
        required_input_keys=("snippet_id", "snippets_dir"),
    ),
    ActionSpec(
        kind="cv.export_repro_bundle",
        competence="cv",
        title="Export CV repro bundle",
        risk_level=ActionRiskLevel.MEDIUM,
        permission_required=True,
        required_input_keys=("export_root",),
    ),
    ActionSpec(
        kind="cv.apply_param_patch",
        competence="cv",
        title="Apply CV method parameter patch",
        risk_level=ActionRiskLevel.MEDIUM,
        permission_required=True,
        required_input_keys=("patch",),
    ),
    ActionSpec(
        kind="cv.apply_cross_mode_param_patch",
        competence="cv",
        title="Apply CV method parameter patch in another mode",
        risk_level=ActionRiskLevel.MEDIUM,
        permission_required=True,
        required_input_keys=("mode", "patch"),
    ),
    ActionSpec(
        kind="cv.industrial.explain_context",
        competence="cv",
        title="Explain industrial CV context",
    ),
    ActionSpec(
        kind="cv.industrial.validate_plan",
        competence="cv",
        title="Validate industrial CV plan",
    ),
    ActionSpec(
        kind="cv.industrial.explain_spatial_contract",
        competence="cv",
        title="Explain industrial CV spatial contract",
    ),
    ActionSpec(
        kind="cv.industrial.explain_measurement",
        competence="cv",
        title="Explain industrial CV measurements",
    ),
    ActionSpec(
        kind="cv.industrial.explain_tolerance_result",
        competence="cv",
        title="Explain industrial CV tolerance result",
    ),
    ActionSpec(
        kind="cv.industrial.summarize_run",
        competence="cv",
        title="Summarize industrial CV run",
    ),
    ActionSpec(
        kind="cv.industrial.list_presets",
        competence="cv",
        title="List Industrial CV task presets",
    ),
    ActionSpec(
        kind="cv.industrial.recommend_preset",
        competence="cv",
        title="Recommend an Industrial CV task preset",
        required_input_keys=("task_card",),
        input_aliases={
            "task_card": (
                "industrial_task_card",
                "task",
                "task_intent",
            ),
        },
    ),
    ActionSpec(
        kind="cv.industrial.create_plan_draft",
        competence="cv",
        title="Draft Industrial CV task plan",
        risk_level=ActionRiskLevel.MEDIUM,
        permission_required=True,
        policy_gate="cv_mode_plan_mutation",
        required_input_keys=("draft_plan", "expected_context_revision"),
        input_aliases={"draft_plan": ("plan_draft", "plan")},
    ),
    ActionSpec(
        kind="cv.industrial.create_preset_plan_draft",
        competence="cv",
        title="Draft Industrial CV task plan from preset",
        risk_level=ActionRiskLevel.MEDIUM,
        permission_required=True,
        policy_gate="cv_mode_plan_mutation",
        required_input_keys=(
            "task_card",
            "expected_context_revision",
        ),
        input_aliases={
            "task_card": (
                "industrial_task_card",
                "task",
                "task_intent",
            ),
        },
    ),
    ActionSpec(
        kind="cv.industrial.patch_plan_draft",
        competence="cv",
        title="Patch Industrial CV task plan",
        risk_level=ActionRiskLevel.MEDIUM,
        permission_required=True,
        policy_gate="cv_mode_plan_mutation",
        required_input_keys=("replacement_plan", "expected_context_revision"),
        input_aliases={
            "replacement_plan": ("draft_plan", "plan_draft"),
        },
    ),
    ActionSpec(
        kind="cv.industrial.create_review_draft",
        competence="cv",
        title="Draft Industrial candidate decision",
        risk_level=ActionRiskLevel.MEDIUM,
        permission_required=True,
        policy_gate="cv_mode_review",
        required_input_keys=("review_draft", "expected_context_revision"),
        input_aliases={"review_draft": ("draft_review", "review", "decision")},
    ),
    ActionSpec(
        kind="cv.industrial.prepare_markup_promotion_patch",
        competence="cv",
        title="Draft Industrial canonical markup apply",
        risk_level=ActionRiskLevel.MEDIUM,
        permission_required=True,
        policy_gate="cv_mode_review",
        required_input_keys=("review_decision", "expected_context_revision"),
        input_aliases={
            "review_decision": ("review_draft", "draft_review", "review", "decision"),
        },
    ),
    ActionSpec(
        kind="cv.industrial.prepare_export_draft",
        competence="cv",
        title="Draft Industrial evidence manifest",
        risk_level=ActionRiskLevel.MEDIUM,
        permission_required=True,
        policy_gate="cv_mode_export",
        required_input_keys=("export_draft", "expected_context_revision"),
        input_aliases={
            "export_draft": ("draft_export", "export_manifest", "manifest"),
        },
    ),
    ActionSpec(
        kind="cv.general.explain_context",
        competence="cv",
        title="Explain general image CV context",
    ),
    ActionSpec(
        kind="cv.general.explain_markup_links",
        competence="cv",
        title="Explain general image markup links",
    ),
    ActionSpec(
        kind="cv.general.create_markup_refs",
        competence="cv",
        title="Create general image markup refs",
        required_input_keys=("candidates", "source_id"),
        input_aliases={"source_id": ("source_ref", "source")},
    ),
    ActionSpec(
        kind="cv.general.create_review_draft",
        competence="cv",
        title="Create general image review draft",
        risk_level=ActionRiskLevel.MEDIUM,
        permission_required=True,
        required_input_keys=("review_draft", "expected_context_revision"),
        input_aliases={"review_draft": ("draft_review", "review", "decision")},
    ),
    ActionSpec(
        kind="cv.general.prepare_markup_promotion_patch",
        competence="cv",
        title="Prepare general image markup promotion patch",
        risk_level=ActionRiskLevel.MEDIUM,
        permission_required=True,
        required_input_keys=("review_decision", "expected_context_revision"),
        input_aliases={
            "review_decision": ("review_draft", "draft_review", "review", "decision"),
        },
    ),
    ActionSpec(
        kind="cv.gui_automation.explain_context",
        competence="cv",
        title="Explain GUI automation CV context",
    ),
    ActionSpec(
        kind="cv.gui_automation.explain_markup_links",
        competence="cv",
        title="Explain GUI automation markup links",
    ),
    ActionSpec(
        kind="cv.gui_automation.create_markup_refs",
        competence="cv",
        title="Create GUI automation markup refs",
        required_input_keys=("candidates", "source_id"),
        input_aliases={"source_id": ("source_ref", "source")},
    ),
    ActionSpec(
        kind="cv.gui_automation.create_review_draft",
        competence="cv",
        title="Create GUI automation review draft",
        risk_level=ActionRiskLevel.MEDIUM,
        permission_required=True,
        required_input_keys=("review_draft", "expected_context_revision"),
        input_aliases={"review_draft": ("draft_review", "review", "decision")},
    ),
    ActionSpec(
        kind="cv.gui_automation.prepare_markup_promotion_patch",
        competence="cv",
        title="Prepare GUI automation markup promotion patch",
        risk_level=ActionRiskLevel.MEDIUM,
        permission_required=True,
        required_input_keys=("review_decision", "expected_context_revision"),
        input_aliases={
            "review_decision": ("review_draft", "draft_review", "review", "decision"),
        },
    ),
    ActionSpec(
        kind="cv.ground_robotics.explain_context",
        competence="cv",
        title="Explain ground robotics CV context",
    ),
    ActionSpec(
        kind="cv.ground_robotics.explain_markup_links",
        competence="cv",
        title="Explain ground robotics markup links",
    ),
    ActionSpec(
        kind="cv.ground_robotics.summarize_run",
        competence="cv",
        title="Summarize ground robotics CV run",
    ),
    ActionSpec(
        kind="cv.ground_robotics.validate_sensor_contracts",
        competence="cv",
        title="Validate ground robotics sensor contracts",
    ),
    ActionSpec(
        kind="cv.ground_robotics.validate_transform_contract",
        competence="cv",
        title="Validate ground robotics transform contract",
    ),
    ActionSpec(
        kind="cv.ground_robotics.explain_traversability",
        competence="cv",
        title="Explain ground robotics traversability",
    ),
    ActionSpec(
        kind="cv.ground_robotics.explain_localization",
        competence="cv",
        title="Explain ground robotics localization",
    ),
    ActionSpec(
        kind="cv.ground_robotics.explain_map",
        competence="cv",
        title="Explain ground robotics map",
    ),
    ActionSpec(
        kind="cv.ground_robotics.create_plan_draft",
        competence="cv",
        title="Draft deferred Ground Robotics CV task plan",
        risk_level=ActionRiskLevel.MEDIUM,
        permission_required=True,
        policy_gate="cv_mode_plan_mutation",
        required_input_keys=("draft_plan",),
        input_aliases={"draft_plan": ("plan_draft", "plan")},
    ),
    ActionSpec(
        kind="cv.ground_robotics.patch_plan_draft",
        competence="cv",
        title="Patch deferred Ground Robotics CV task plan",
        risk_level=ActionRiskLevel.MEDIUM,
        permission_required=True,
        policy_gate="cv_mode_plan_mutation",
        required_input_keys=("replacement_plan", "expected_context_revision"),
        input_aliases={
            "replacement_plan": ("draft_plan", "plan_draft"),
        },
    ),
    ActionSpec(
        kind="cv.ground_robotics.create_review_draft",
        competence="cv",
        title="Draft deferred Ground Robotics candidate decision",
        risk_level=ActionRiskLevel.MEDIUM,
        permission_required=True,
        policy_gate="cv_mode_review",
        required_input_keys=("review_draft", "expected_context_revision"),
        input_aliases={"review_draft": ("draft_review", "review", "decision")},
    ),
    ActionSpec(
        kind="cv.ground_robotics.prepare_markup_promotion_patch",
        competence="cv",
        title="Draft deferred Ground Robotics candidate-to-markup patch",
        risk_level=ActionRiskLevel.MEDIUM,
        permission_required=True,
        policy_gate="cv_mode_review",
        required_input_keys=("review_decision", "expected_context_revision"),
        input_aliases={
            "review_decision": ("review_draft", "draft_review", "review", "decision"),
        },
    ),
    ActionSpec(
        kind="cv.ground_robotics.prepare_export_draft",
        competence="cv",
        title="Draft deferred Ground Robotics evidence manifest",
        risk_level=ActionRiskLevel.MEDIUM,
        permission_required=True,
        policy_gate="cv_mode_export",
        required_input_keys=("export_draft", "expected_context_revision"),
        input_aliases={
            "export_draft": ("draft_export", "export_manifest", "manifest"),
        },
    ),
    ActionSpec(
        kind="cv.uav.explain_context",
        competence="cv",
        title="Explain UAV CV context",
    ),
    ActionSpec(
        kind="cv.uav.validate_source_bundle",
        competence="cv",
        title="Validate UAV CV source bundle",
    ),
    ActionSpec(
        kind="cv.uav.validate_geospatial_contract",
        competence="cv",
        title="Validate UAV CV geospatial contract",
    ),
    ActionSpec(
        kind="cv.uav.preflight_inputs",
        competence="cv",
        title="Preflight UAV CV inputs",
        required_input_keys=("inputs",),
        input_aliases={"inputs": ("input_bundle",)},
    ),
    ActionSpec(
        kind="cv.uav.explain_detection_or_track",
        competence="cv",
        title="Explain UAV CV detection or track",
    ),
    ActionSpec(
        kind="cv.uav.explain_change_result",
        competence="cv",
        title="Explain UAV CV change result",
    ),
    ActionSpec(
        kind="cv.uav.explain_markup_links",
        competence="cv",
        title="Explain UAV CV markup links",
    ),
    ActionSpec(
        kind="cv.uav.summarize_run",
        competence="cv",
        title="Summarize UAV CV run",
    ),
    ActionSpec(
        kind="cv.uav.list_presets",
        competence="cv",
        title="List safe UAV CV task presets",
    ),
    ActionSpec(
        kind="cv.uav.recommend_preset",
        competence="cv",
        title="Recommend a UAV CV task preset",
        required_input_keys=("task_card",),
        input_aliases={
            "task_card": ("uav_task_card", "task", "task_intent"),
        },
    ),
    ActionSpec(
        kind="cv.uav.create_plan_draft",
        competence="cv",
        title="Draft UAV CV task plan",
        risk_level=ActionRiskLevel.MEDIUM,
        permission_required=True,
        policy_gate="cv_mode_plan_mutation",
        required_input_keys=("draft_plan",),
        input_aliases={"draft_plan": ("plan_draft", "plan")},
    ),
    ActionSpec(
        kind="cv.uav.create_preset_plan_draft",
        competence="cv",
        title="Draft UAV CV task plan from a safe preset",
        risk_level=ActionRiskLevel.MEDIUM,
        permission_required=True,
        policy_gate="cv_mode_plan_mutation",
        required_input_keys=("task_card",),
        input_aliases={
            "task_card": ("uav_task_card", "task", "task_intent"),
        },
    ),
    ActionSpec(
        kind="cv.uav.patch_plan_draft",
        competence="cv",
        title="Patch UAV CV task plan",
        risk_level=ActionRiskLevel.MEDIUM,
        permission_required=True,
        policy_gate="cv_mode_plan_mutation",
        required_input_keys=("replacement_plan", "expected_context_revision"),
        input_aliases={
            "replacement_plan": ("draft_plan", "plan_draft"),
        },
    ),
    ActionSpec(
        kind="cv.uav.create_review_draft",
        competence="cv",
        title="Draft blocked UAV candidate decision",
        risk_level=ActionRiskLevel.MEDIUM,
        permission_required=True,
        policy_gate="cv_mode_review",
        required_input_keys=("review_draft", "expected_context_revision"),
        input_aliases={"review_draft": ("draft_review", "review", "decision")},
    ),
    ActionSpec(
        kind="cv.uav.prepare_markup_promotion_patch",
        competence="cv",
        title="Draft blocked UAV candidate-to-markup patch",
        risk_level=ActionRiskLevel.MEDIUM,
        permission_required=True,
        policy_gate="cv_mode_review",
        required_input_keys=("review_decision", "expected_context_revision"),
        input_aliases={
            "review_decision": ("review_draft", "draft_review", "review", "decision"),
        },
    ),
    ActionSpec(
        kind="cv.uav.prepare_export_draft",
        competence="cv",
        title="Draft blocked UAV evidence manifest",
        risk_level=ActionRiskLevel.MEDIUM,
        permission_required=True,
        policy_gate="cv_mode_export",
        required_input_keys=("export_draft", "expected_context_revision"),
        input_aliases={
            "export_draft": ("draft_export", "export_manifest", "manifest"),
        },
    ),
    ActionSpec(
        kind="capture.explain_state",
        competence="capture",
        title="Explain capture state",
        summary="Read the attached Capture timeline, also used by Selector Canvas: source, frame count, "
                "current frame (zero-based), playback and recording state. Does not send frame pixels.",
    ),
    ActionSpec(
        kind="capture.explain_source_error",
        competence="capture",
        title="Explain capture source error",
    ),
    ActionSpec(
        kind="capture.explain_export_options",
        competence="capture",
        title="Explain capture export options",
    ),
    ActionSpec(
        kind="capture.summarize_timeline_selection",
        competence="capture",
        title="Summarize capture timeline selection",
        summary="Read selected frame ranges and the active range of the attached Capture/Selector timeline. "
                "Frame indices are zero-based and range endpoints inclusive. Does not change the timeline or send images.",
    ),
    ActionSpec(
        kind="capture.explain_frame_statistics",
        competence="capture",
        title="Explain capture frame statistics",
    ),
    ActionSpec(
        kind="capture.explain_automation_context",
        competence="capture",
        title="Explain capture automation context",
    ),
    ActionSpec(
        kind="capture.explain_action_cv_artifacts",
        competence="capture",
        title="Explain capture Action CV artifacts",
    ),
    ActionSpec(
        kind="capture.explain_action_cv_review_state",
        competence="capture",
        title="Explain capture Action CV review state",
    ),
    ActionSpec(
        kind="capture.explain_action_cv_llm_artifacts",
        competence="capture",
        title="Explain capture Action CV LLM artifacts",
    ),
    ActionSpec(
        kind="capture.open_preview",
        competence="capture",
        title="Open capture preview",
        risk_level=ActionRiskLevel.LOW,
        can_apply_directly=True,
    ),
    ActionSpec(
        kind="capture.open_source_manager",
        competence="capture",
        title="Open capture source manager",
        risk_level=ActionRiskLevel.LOW,
        can_apply_directly=True,
    ),
    ActionSpec(
        kind="capture.open_automation_context_folder",
        competence="capture",
        title="Open capture automation context folder",
        risk_level=ActionRiskLevel.LOW,
        can_apply_directly=True,
    ),
    ActionSpec(
        kind="capture.open_action_cv_artifacts_folder",
        competence="capture",
        title="Open capture Action CV artifacts folder",
        risk_level=ActionRiskLevel.LOW,
        can_apply_directly=True,
    ),
    ActionSpec(
        kind="capture.open_action_cv_exports_folder",
        competence="capture",
        title="Open capture Action CV exports folder",
        risk_level=ActionRiskLevel.LOW,
        can_apply_directly=True,
    ),
    ActionSpec(
        kind="capture.open_action_cv_diagnostics_folder",
        competence="capture",
        title="Open capture Action CV diagnostics folder",
        risk_level=ActionRiskLevel.LOW,
        can_apply_directly=True,
    ),
    ActionSpec(
        kind="capture.open_action_cv_llm_requests_folder",
        competence="capture",
        title="Open capture Action CV LLM requests folder",
        risk_level=ActionRiskLevel.LOW,
        can_apply_directly=True,
    ),
    ActionSpec(
        kind="capture.open_action_cv_llm_responses_folder",
        competence="capture",
        title="Open capture Action CV LLM responses folder",
        risk_level=ActionRiskLevel.LOW,
        can_apply_directly=True,
    ),
    ActionSpec(
        kind="capture.send_frames_to_cv",
        competence="capture",
        title="Send capture frames to CV",
        risk_level=ActionRiskLevel.MEDIUM,
        permission_required=True,
    ),
    ActionSpec(
        kind="capture.repair_source",
        competence="capture",
        title="Repair capture source",
        risk_level=ActionRiskLevel.MEDIUM,
        permission_required=True,
    ),
    ActionSpec(
        kind="capture.export_repro_bundle",
        competence="capture",
        title="Export capture repro bundle",
        risk_level=ActionRiskLevel.MEDIUM,
        permission_required=True,
    ),
    ActionSpec(
        kind="capture.open_export_folder",
        competence="capture",
        title="Open capture export folder",
        risk_level=ActionRiskLevel.LOW,
        can_apply_directly=True,
    ),
    ActionSpec(
        kind="capture.open_capture_settings",
        competence="capture",
        title="Open capture settings",
        risk_level=ActionRiskLevel.LOW,
        can_apply_directly=True,
        input_aliases={"page": ("initial_page",)},
    ),
    ActionSpec(
        kind="capture.open_action_cv_review",
        competence="capture",
        title="Open Action CV review",
        risk_level=ActionRiskLevel.LOW,
        can_apply_directly=True,
    ),
    ActionSpec(
        kind="capture.open_action_cv_llm_settings",
        competence="capture",
        title="Open Action CV LLM settings",
        risk_level=ActionRiskLevel.LOW,
        can_apply_directly=True,
    ),
    ActionSpec(
        kind="capture.export_frames_png",
        competence="capture",
        title="Export capture frames to PNG",
        risk_level=ActionRiskLevel.MEDIUM,
        permission_required=True,
        required_input_keys=("directory",),
        input_aliases={"directory": ("path", "output_dir")},
    ),
    ActionSpec(
        kind="capture.clear_frames",
        competence="capture",
        title="Clear capture frames",
        risk_level=ActionRiskLevel.DESTRUCTIVE,
        permission_required=True,
    ),
    ActionSpec(
        kind="capture.set_fps",
        competence="capture",
        title="Set capture FPS",
        risk_level=ActionRiskLevel.MEDIUM,
        permission_required=True,
        required_input_keys=("fps",),
        input_aliases={"fps": ("value", "target_fps")},
    ),
    ActionSpec(
        kind="capture.select_source_draft",
        competence="capture",
        title="Select capture source draft",
        risk_level=ActionRiskLevel.MEDIUM,
        permission_required=True,
        input_aliases={
            "source_type": ("type",),
            "source_path": ("path",),
            "stream_url": ("url",),
        },
    ),
    ActionSpec(
        kind="capture.create_timeline_selection",
        competence="capture",
        title="Create capture timeline selection",
        risk_level=ActionRiskLevel.MEDIUM,
        permission_required=True,
        required_input_keys=("start_frame", "end_frame"),
    ),
    ActionSpec(
        kind="capture.edit_timeline_selection",
        competence="capture",
        title="Edit capture timeline selection",
        risk_level=ActionRiskLevel.MEDIUM,
        permission_required=True,
        required_input_keys=("selection_id",),
    ),
    ActionSpec(
        kind="capture.remove_timeline_selection",
        competence="capture",
        title="Remove capture timeline selection",
        risk_level=ActionRiskLevel.MEDIUM,
        permission_required=True,
        required_input_keys=("selection_id",),
    ),
    ActionSpec(
        kind="capture.focus_timeline_selection",
        competence="capture",
        title="Focus capture timeline selection",
        risk_level=ActionRiskLevel.MEDIUM,
        permission_required=True,
        required_input_keys=("selection_id",),
    ),
    ActionSpec(
        kind="capture.create_action_cv_consumer_request",
        competence="capture",
        title="Create Action CV consumer request",
        risk_level=ActionRiskLevel.MEDIUM,
        permission_required=True,
        needs_screph_agent=True,
    ),
    ActionSpec(
        kind="capture.import_action_cv_project_graph",
        competence="capture",
        title="Import Action CV project graph",
        risk_level=ActionRiskLevel.MEDIUM,
        permission_required=True,
    ),
    ActionSpec(
        kind="codegen.explain_handoff",
        competence="codegen",
        title="Explain Screph Code handoff",
        required_input_keys=("context",),
    ),
    ActionSpec(
        kind="codegen.prepare_context",
        competence="codegen",
        title="Prepare Screph Code context",
        required_input_keys=("context",),
    ),
    ActionSpec(
        kind="codegen.list_sessions",
        competence="codegen",
        title="List active Screph Code sessions",
    ),
    ActionSpec(
        kind="codegen.open_workspace",
        competence="codegen",
        title="Open Screph Code workspace",
        risk_level=ActionRiskLevel.LOW,
        can_apply_directly=True,
    ),
    ActionSpec(
        kind="codegen.send_context",
        competence="codegen",
        title="Send prepared context to Screph Code",
        risk_level=ActionRiskLevel.MEDIUM,
        permission_required=True,
        required_input_keys=("context",),
    ),
    ActionSpec(
        kind="codegen.review_result",
        competence="codegen",
        title="Review Screph Code result",
        risk_level=ActionRiskLevel.LOW,
        policy_gate="codegen_review",
    ),
    ActionSpec(
        kind="tree_module.explain_freshness",
        competence="tree_modules",
        title="Explain tree module freshness",
        risk_level=ActionRiskLevel.LOW,
        required_input_keys=("module_id",),
    ),
    ActionSpec(
        kind="tree_module.create",
        competence="tree_modules",
        title="Create tree module",
        risk_level=ActionRiskLevel.MEDIUM,
        permission_required=True,
        policy_gate="tree_module_apply",
        required_input_keys=("root_element_id", "name", "class_name"),
    ),
    ActionSpec(
        kind="tree_module.bulk_refresh_stale",
        competence="tree_modules",
        title="Refresh all stale tree modules",
        risk_level=ActionRiskLevel.MEDIUM,
        permission_required=True,
        policy_gate="tree_module_apply",
    ),
    ActionSpec(
        kind="tree_module.remove_registry_binding",
        competence="tree_modules",
        title="Remove tree module registry binding",
        risk_level=ActionRiskLevel.MEDIUM,
        permission_required=True,
        policy_gate="tree_module_apply",
        required_input_keys=("module_id",),
    ),
    ActionSpec(
        kind="tree_module.summarize_context",
        competence="tree_modules",
        title="Summarize tree module context",
        risk_level=ActionRiskLevel.LOW,
        required_input_keys=("module_id",),
    ),
    ActionSpec(
        kind="tree_module.refresh",
        competence="tree_modules",
        title="Refresh tree module",
        risk_level=ActionRiskLevel.MEDIUM,
        permission_required=True,
        policy_gate="tree_module_apply",
        required_input_keys=("module_id",),
    ),
    ActionSpec(
        kind="tree_module.create_agent_task",
        competence="tree_modules",
        title="Create tree module agent task",
        risk_level=ActionRiskLevel.MEDIUM,
        permission_required=True,
        policy_gate="tree_module_apply",
        required_input_keys=("module_id",),
    ),
    ActionSpec(
        kind="tree_module.copy_agent_context",
        competence="tree_modules",
        title="Copy tree module agent context",
        risk_level=ActionRiskLevel.MEDIUM,
        permission_required=True,
        required_input_keys=("module_id",),
    ),
    ActionSpec(
        kind="tree_module.send_to_screph_code",
        competence="tree_modules",
        title="Send tree module context to Screph Code",
        risk_level=ActionRiskLevel.MEDIUM,
        permission_required=True,
        required_input_keys=("module_id",),
    ),
    ActionSpec(
        kind="project.explain_schema_status",
        competence="project_data",
        adapter_key="project_data",
        title="Explain canonical project schema status",
        risk_level=ActionRiskLevel.LOW,
        input_aliases={"project_path": ("path",)},
    ),
    ActionSpec(
        kind="project.explain_artifact_validation",
        competence="project_data",
        adapter_key="project_data",
        title="Explain canonical project artifact validation",
        risk_level=ActionRiskLevel.LOW,
        input_aliases={"project_path": ("path",)},
    ),
    ActionSpec(
        kind="project.validate_artifacts",
        competence="project_data",
        adapter_key="project_data",
        title="Validate canonical project artifacts",
        risk_level=ActionRiskLevel.MEDIUM,
        permission_required=True,
        input_aliases={"project_path": ("path",)},
    ),
    ActionSpec(
        kind="project.audit_history_mirror",
        competence="project_data",
        adapter_key="project_data",
        title="Audit project agent history mirror",
        risk_level=ActionRiskLevel.LOW,
        input_aliases={"project_path": ("path",)},
    ),
    ActionSpec(
        kind="project.export_for_ai_agent",
        competence="project_data",
        adapter_key="project_data",
        title="Export canonical project for AI agent",
        risk_level=ActionRiskLevel.MEDIUM,
        permission_required=True,
        required_input_keys=("output_path",),
        input_aliases={"project_path": ("path",), "output_path": ("destination",)},
    ),
    ActionSpec(
        kind="project.export_for_automation",
        competence="project_data",
        adapter_key="project_data",
        title="Export canonical project for automation",
        risk_level=ActionRiskLevel.MEDIUM,
        permission_required=True,
        required_input_keys=("output_path",),
        input_aliases={"project_path": ("path",), "output_path": ("destination",)},
    ),
    ActionSpec(
        kind="automation.explain_project_readiness",
        competence="automation",
        adapter_key="automation_runtime",
        title="Explain automation project readiness",
        input_aliases={"project_path": ("path",)},
    ),
    ActionSpec(
        kind="automation.validate_project",
        competence="automation",
        adapter_key="automation_runtime",
        title="Validate automation project",
        risk_level=ActionRiskLevel.LOW,
        can_apply_directly=True,
        input_aliases={"project_path": ("path",)},
    ),
    ActionSpec(
        kind="automation.explain_coordinate_contract",
        competence="automation",
        adapter_key="automation_runtime",
        title="Explain automation coordinate contract",
        input_aliases={"project_path": ("path",)},
    ),
    ActionSpec(
        kind="automation.explain_input_backend",
        competence="automation",
        adapter_key="automation_runtime",
        title="Explain automation input backend",
    ),
    ActionSpec(
        kind="automation.summarize_evt_trace",
        competence="automation",
        adapter_key="automation_runtime",
        title="Summarize automation EVT trace",
    ),
    ActionSpec(
        kind="automation.create_script_draft",
        competence="automation",
        adapter_key="automation_runtime",
        title="Create automation script draft",
        risk_level=ActionRiskLevel.MEDIUM,
        permission_required=True,
        input_aliases={
            "project_path": ("path",),
            "recording_path": ("recording", "source_path"),
            "draft_path": ("output_path",),
        },
    ),
    ActionSpec(
        kind="automation.test_input_device",
        competence="automation",
        adapter_key="automation_runtime",
        title="Test automation input device",
        risk_level=ActionRiskLevel.HIGH,
        permission_required=True,
        policy_gate="automation_execution",
        input_aliases={"probe_mode": ("mode",)},
    ),
    ActionSpec(
        kind="automation.explain_execution_readiness",
        competence="automation",
        adapter_key="automation_runtime",
        title="Explain automation script execution readiness",
        input_aliases={"project_path": ("path",), "script_path": ("script",)},
    ),
    ActionSpec(
        kind="automation.open_manager_with_project",
        competence="automation",
        adapter_key="automation_runtime",
        title="Open Automation Manager with project",
        risk_level=ActionRiskLevel.LOW,
        can_apply_directly=True,
        input_aliases={"project_path": ("path",), "script_path": ("script",)},
    ),
    ActionSpec(
        kind="automation.prepare_recorded_replay",
        competence="automation",
        adapter_key="automation_runtime",
        title="Prepare automation recorded replay",
        risk_level=ActionRiskLevel.MEDIUM,
        permission_required=True,
        policy_gate="automation_execution",
        input_aliases={
            "project_path": ("path",),
            "script_path": ("script",),
            "recording_path": ("recording", "source_path"),
        },
    ),
    ActionSpec(
        kind="automation.export_repro_context",
        competence="automation",
        adapter_key="automation_runtime",
        title="Export automation repro context",
        risk_level=ActionRiskLevel.MEDIUM,
        permission_required=True,
        input_aliases={
            "project_path": ("path",),
            "script_path": ("script",),
            "recording_path": ("recording", "source_path"),
            "export_dir": ("directory", "output_dir"),
        },
    ),
    ActionSpec(
        kind="automation.run_replay",
        competence="automation",
        adapter_key="automation_runtime",
        title="Run automation replay",
        risk_level=ActionRiskLevel.HIGH,
        permission_required=True,
        policy_gate="automation_execution",
        input_aliases={"project_path": ("path",), "script_path": ("script",)},
    ),
    ActionSpec(
        kind="gui.explain_current_page",
        competence="settings_dependencies",
        title="Explain current settings page",
    ),
    ActionSpec(
        kind="settings.explain_registry",
        competence="settings_dependencies",
        title="Explain settings registry",
    ),
    ActionSpec(
        kind="settings.explain_key",
        competence="settings_dependencies",
        title="Explain settings key",
        required_input_keys=("key",),
        input_aliases={"key": ("setting_key",)},
    ),
    ActionSpec(
        kind="settings.explain_issue",
        competence="settings_dependencies",
        title="Explain settings issue",
        input_aliases={"key": ("setting_key",)},
    ),
    ActionSpec(
        kind="settings.search_pages",
        competence="settings_dependencies",
        title="Search settings pages",
        required_input_keys=("query",),
        input_aliases={"query": ("text",)},
    ),
    ActionSpec(
        kind="settings.open_page",
        competence="settings_dependencies",
        title=QCoreApplication.translate("AgentSettings", "Открыть страницу программы"),
        summary="Use page_id returned by settings.list_pages, or query from settings.search_pages to open an available page or nested section.",
        risk_level=ActionRiskLevel.LOW,
        can_apply_directly=True,
        input_aliases={"page": ("page_id", "target")},
    ),
    ActionSpec(
        kind="settings.list_pages", competence="settings_dependencies",
        title=QCoreApplication.translate("AgentSettings", "Прочитать страницы программы"),
        summary="List the connected window's actual pages, stable page_id values, translated titles and active page without creating lazy pages.",
    ),
    ActionSpec(
        kind="settings.list_values", competence="settings_dependencies",
        title=QCoreApplication.translate("AgentSettings", "Найти настройки программы"),
        summary="Discover all non-secret user settings with pagination. Read a value before changing it.",
    ),
    ActionSpec(
        kind="settings.read_value", competence="settings_dependencies",
        title=QCoreApplication.translate("AgentSettings", "Прочитать настройку и её ревизию"), required_input_keys=("key",),
    ),
    ActionSpec(
        kind="settings.patch_values", competence="settings_dependencies",
        title=QCoreApplication.translate("AgentSettings", "Изменить несколько настроек"),
        summary="Read each setting first and supply its revision. Validate the entire patch before saving; inspect the receipt for application timing.",
        risk_level=ActionRiskLevel.MEDIUM, permission_required=True,
        required_input_keys=("patch", "expected_revisions"),
    ),
    ActionSpec(
        kind="settings.set_non_secret_value",
        competence="settings_dependencies",
        title="Set non-secret setting value",
        risk_level=ActionRiskLevel.MEDIUM,
        permission_required=True,
        required_input_keys=("key", "value", "expected_revision"),
        input_aliases={"key": ("setting_key",)},
    ),
    ActionSpec(
        kind="settings.reset_value_to_default",
        competence="settings_dependencies",
        title="Reset non-secret setting to default",
        risk_level=ActionRiskLevel.MEDIUM,
        permission_required=True,
        required_input_keys=("key", "expected_revision"),
        input_aliases={"key": ("setting_key",)},
    ),
    ActionSpec(
        kind="runtime_dependency.job_status",
        competence="runtime_dependencies",
        title=QCoreApplication.translate("RuntimeDependenciesAgentAdapter", "Прочитать состояние задания runtime dependency"),
        required_input_keys=("job_id",),
        input_schema={
            "type": "object", "additionalProperties": False, "required": ["job_id"],
            "properties": {"job_id": {
                "type": "string", "minLength": 36, "maxLength": 36,
                "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
            }},
        },
    ),
    ActionSpec(
        kind="runtime_dependency.cancel_job",
        competence="runtime_dependencies",
        title=QCoreApplication.translate("RuntimeDependenciesAgentAdapter", "Отменить задание runtime dependency"),
        risk_level=ActionRiskLevel.LOW,
        can_apply_directly=True,
        required_input_keys=("job_id",),
        input_schema={
            "type": "object", "additionalProperties": False, "required": ["job_id"],
            "properties": {"job_id": {
                "type": "string", "minLength": 36, "maxLength": 36,
                "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
            }},
        },
    ),
    ActionSpec(
        kind="runtime_dependency.retry_cleanup",
        competence="runtime_dependencies",
        title=QCoreApplication.translate("RuntimeDependenciesAgentAdapter", "Повторить очистку задания runtime dependency"),
        risk_level=ActionRiskLevel.LOW,
        can_apply_directly=True,
        required_input_keys=("job_id",),
        input_schema={
            "type": "object", "additionalProperties": False, "required": ["job_id"],
            "properties": {"job_id": {
                "type": "string", "minLength": 36, "maxLength": 36,
                "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
            }},
        },
    ),
    ActionSpec(
        kind="runtime_dependency.explain_status",
        competence="runtime_dependencies",
        title="Explain runtime dependency status",
        input_aliases={"component_id": ("component", "dependency_id")},
    ),
    ActionSpec(
        kind="runtime_dependency.explain_runtime_plan",
        competence="runtime_dependencies",
        title="Explain runtime dependency plan",
        input_aliases={"component_id": ("component", "dependency_id")},
    ),
    ActionSpec(
        kind="dependencies.explain_runtime_plan",
        competence="runtime_dependencies",
        adapter_key="runtime_dependencies",
        title="Explain dependency runtime plan",
        input_aliases={"component_id": ("component", "dependency_id")},
    ),
    ActionSpec(
        kind="runtime_dependency.open_settings",
        competence="runtime_dependencies",
        title="Open runtime dependency settings",
        risk_level=ActionRiskLevel.LOW,
        can_apply_directly=True,
        input_aliases={"component_id": ("component", "dependency_id")},
    ),
    ActionSpec(
        kind="runtime_dependency.open_log_path",
        competence="runtime_dependencies",
        title="Open runtime dependency log path",
        risk_level=ActionRiskLevel.LOW,
        can_apply_directly=True,
        input_aliases={"component_id": ("component", "dependency_id")},
    ),
    ActionSpec(
        kind="dependencies.open_log_path",
        competence="runtime_dependencies",
        adapter_key="runtime_dependencies",
        title="Open dependency runtime log path",
        risk_level=ActionRiskLevel.LOW,
        can_apply_directly=True,
        input_aliases={"component_id": ("component", "dependency_id")},
    ),
    ActionSpec(
        kind="runtime_dependency.repair",
        competence="runtime_dependencies",
        title="Repair runtime dependency",
        summary=(
            "Install or repair an enabled local component. For ocr.neural.runtime, "
            "the approved job downloads pinned CPU wheels and models when absent. "
            "Read the plan first; configure runtime_dependencies.components through "
            "settings if disabled. Open runtime_dependency.open_settings to refresh "
            "readiness after a policy change, then preview/apply repair and observe "
            "job_status until completion."
        ),
        risk_level=ActionRiskLevel.HIGH,
        permission_required=True,
        policy_gate="runtime_dependency_execute",
        required_input_keys=("component_id",),
        input_aliases={"component_id": ("component", "dependency_id")},
    ),
    ActionSpec(
        kind="runtime_dependency.remove_local",
        competence="runtime_dependencies",
        title="Remove local runtime dependency",
        risk_level=ActionRiskLevel.DESTRUCTIVE,
        permission_required=True,
        policy_gate="runtime_dependency_execute",
        required_input_keys=("component_id",),
        input_aliases={"component_id": ("component", "dependency_id")},
    ),
    ActionSpec(
        kind="runtime_dependency.download_external_pack",
        competence="runtime_dependencies",
        title="Download external runtime pack",
        risk_level=ActionRiskLevel.HIGH,
        permission_required=True,
        policy_gate="runtime_dependency_execute",
        required_input_keys=("component_id",),
        input_aliases={"component_id": ("component", "dependency_id")},
    ),
    ActionSpec(
        kind="runtime_dependency.open_download_cache",
        competence="runtime_dependencies",
        title="Open runtime pack download cache",
        risk_level=ActionRiskLevel.LOW,
        can_apply_directly=True,
        required_input_keys=("component_id",),
        input_aliases={"component_id": ("component", "dependency_id")},
    ),
    ActionSpec(
        kind="runtime_dependency.use_downloaded_pack",
        competence="runtime_dependencies",
        title="Use downloaded runtime pack",
        risk_level=ActionRiskLevel.MEDIUM,
        permission_required=True,
        policy_gate="runtime_dependency_execute",
        required_input_keys=("component_id",),
        input_aliases={"component_id": ("component", "dependency_id")},
    ),
    ActionSpec(
        kind="runtime_dependency.clear_download_cache",
        competence="runtime_dependencies",
        title="Clear runtime pack download cache",
        risk_level=ActionRiskLevel.DESTRUCTIVE,
        permission_required=True,
        policy_gate="runtime_dependency_execute",
        required_input_keys=("component_id",),
        input_aliases={"component_id": ("component", "dependency_id")},
    ),
    ActionSpec(
        kind="dependencies.verify_external_pack",
        competence="runtime_dependencies",
        adapter_key="runtime_dependencies",
        title="Verify external runtime pack",
        risk_level=ActionRiskLevel.LOW,
        required_input_keys=("component_id",),
        input_aliases={"component_id": ("component", "dependency_id")},
    ),
    ActionSpec(
        kind="llm.explain_selected_profile",
        competence="llm_diagnostics",
        title="Explain selected LLM profile",
    ),
    ActionSpec(
        kind="llm.explain_role_selection",
        competence="llm_diagnostics",
        title="Explain LLM role selections",
        input_aliases={"role": ("feature",)},
    ),
    ActionSpec(
        kind="llm.summarize_usage",
        competence="llm_diagnostics",
        title="Summarize local LLM usage",
        input_aliases={"role": ("feature",)},
    ),
    ActionSpec(
        kind="llm.check_agent_readiness",
        competence="llm_diagnostics",
        title="Check local agent LLM readiness",
    ),
    ActionSpec(
        kind="llm.open_settings",
        competence="llm_diagnostics",
        title="Open LLM settings",
        risk_level=ActionRiskLevel.LOW,
        can_apply_directly=True,
    ),
    ActionSpec(
        kind="llm.open_role_selector",
        competence="llm_diagnostics",
        title="Open LLM role selector",
        risk_level=ActionRiskLevel.LOW,
        can_apply_directly=True,
        input_aliases={"role": ("feature",)},
    ),
    ActionSpec(
        kind="llm.open_usage_panel",
        competence="llm_diagnostics",
        title="Open LLM usage panel",
        risk_level=ActionRiskLevel.LOW,
        can_apply_directly=True,
    ),
    ActionSpec(
        kind="llm.start_access_check",
        competence="llm_diagnostics",
        title="Start network LLM access check",
        risk_level=ActionRiskLevel.MEDIUM,
        permission_required=True,
        input_aliases={"role": ("feature",)},
    ),
    ActionSpec(
        kind="llm.get_access_check",
        competence="llm_diagnostics",
        title="Read LLM access check status",
        required_input_keys=("job_id",),
    ),
    ActionSpec(
        kind="llm.assign_role_profile",
        competence="llm_diagnostics",
        title="Assign LLM profile to role",
        risk_level=ActionRiskLevel.MEDIUM,
        permission_required=True,
        required_input_keys=("role", "profile_id"),
        input_aliases={"profile_id": ("profile",)},
    ),
    ActionSpec(
        kind="llm.assign_role_model",
        competence="llm_diagnostics",
        title="Assign LLM model to role",
        risk_level=ActionRiskLevel.MEDIUM,
        permission_required=True,
        required_input_keys=("role", "model_id"),
        input_aliases={"model_id": ("model",), "profile_id": ("profile",)},
    ),
    ActionSpec(
        kind="account.explain_state",
        competence="crash_support",
        title="Explain account state",
    ),
    ActionSpec(
        kind="account.explain_auth_error",
        competence="crash_support",
        title="Explain account auth error",
    ),
    ActionSpec(
        kind="account.open_page",
        competence="crash_support",
        title="Open account page",
        risk_level=ActionRiskLevel.LOW,
        can_apply_directly=True,
    ),
    ActionSpec(
        kind="updates.explain_check_result",
        competence="updates",
        title="Explain update check result",
    ),
    ActionSpec(
        kind="updates.open_settings",
        competence="updates",
        title="Open update settings",
        risk_level=ActionRiskLevel.LOW,
        can_apply_directly=True,
    ),
    ActionSpec(
        kind="crash.explain_latest_report",
        competence="crash_support",
        title="Explain latest crash report",
    ),
    ActionSpec(
        kind="crash.open_report_folder",
        competence="crash_support",
        title="Open crash report folder",
        risk_level=ActionRiskLevel.LOW,
        can_apply_directly=True,
    ),
    ActionSpec(
        kind="support.prepare_diagnostics_bundle",
        competence="crash_support",
        title="Prepare local support diagnostics bundle",
        risk_level=ActionRiskLevel.HIGH,
        permission_required=True,
        policy_gate="support_prepare_diagnostics",
    ),
    ActionSpec(
        kind="support.explain_local_bundle_requirements",
        competence="crash_support",
        title="Explain local support bundle requirements",
    ),
    ActionSpec(
        kind="support.open_chat",
        competence="crash_support",
        title="Open support chat",
        risk_level=ActionRiskLevel.LOW,
        can_apply_directly=True,
    ),
    ActionSpec(
        kind="support.open_with_bundle_context",
        competence="crash_support",
        title="Prepare a message to the developer; a person sends it",
        risk_level=ActionRiskLevel.MEDIUM,
        permission_required=True,
    ),
    ActionSpec(
        kind="voice.explain_state",
        competence="voice",
        title="Explain speech input state",
    ),
    ActionSpec(
        kind="voice.open_agent_workspace",
        competence="voice",
        title="Open agent workspace from voice",
        risk_level=ActionRiskLevel.LOW,
        can_apply_directly=True,
        needs_screph_agent=True,
        input_aliases={"text": ("command", "recognized_text")},
    ),
    ActionSpec(
        kind="voice.open_llm_settings",
        competence="voice",
        title="Open shared agent LLM settings",
        risk_level=ActionRiskLevel.LOW,
        can_apply_directly=True,
    ),
    ActionSpec(
        kind="i18n.explain_language_state",
        competence="i18n_docs",
        title="Explain current UI language",
    ),
    ActionSpec(
        kind="i18n.explain_untranslated_text",
        competence="i18n_docs",
        title="Explain untranslated UI text",
    ),
    ActionSpec(
        kind="docs.explain_current_page",
        competence="i18n_docs",
        title="Explain current documentation page",
    ),
    ActionSpec(
        kind="docs.summarize_page",
        competence="i18n_docs",
        title="Summarize in-app documentation page",
        input_aliases={"doc_id": ("page", "page_key")},
    ),
    ActionSpec(
        kind="docs.search",
        competence="i18n_docs",
        title="Search in-app documentation",
        required_input_keys=("query",),
    ),
    ActionSpec(
        kind="docs.open_page",
        competence="i18n_docs",
        title="Open documentation page",
        risk_level=ActionRiskLevel.LOW,
        can_apply_directly=True,
        required_input_keys=("doc_id",),
        input_aliases={"doc_id": ("page", "page_key")},
    ),
    ActionSpec(
        kind="settings.open_language_page",
        competence="i18n_docs",
        title="Open language settings",
        risk_level=ActionRiskLevel.LOW,
        can_apply_directly=True,
    ),
    ActionSpec(
        kind="i18n_docs.open_doc",
        competence="i18n_docs",
        title="Open in-app documentation",
        risk_level=ActionRiskLevel.LOW,
        can_apply_directly=True,
        required_input_keys=("doc_id",),
    ),
)
