"""Owner-backed project publication and correlated Code handoff for Agent."""

from __future__ import annotations

import hashlib
import json
import re
from threading import Event
import uuid
from pathlib import Path
from typing import Any, Mapping

from PySide6.QtCore import QCoreApplication

from ai_agent.contracts import ActionRequest, ActionResult, ActionRiskLevel, ActionSpec, ActionStatus
from project_core.paths import MAX_PROJECT_NAME_BYTES, project_name_problem
from .project_handoff_task import checked_objective, objective_delivery


_MUTATIONS = frozenset({"project.save_current", "project.handoff_to_code"})
_SAVED_RECEIPT_FIELDS = frozenset({"receipt_id", "canonical_path", "project_id", "canonical_sha256"})
_GENERATION_RECEIPT_FIELDS = _SAVED_RECEIPT_FIELDS | {"generation_id", "manifest_sha256"}
_ISSUED_RECEIPT_LIMIT = 64

_CV_CODE_CONTRACT = (
    "\nScreph editable CV contract: if the saved project contains cv_compute_binding, "
    "consume that exact saved recipe from code with "
    "automation_runtime.evaluate_project_cv(project_path, subject_id, frame). "
    "Use the canonical project in this delivery and the subject's stable ID/UUID. "
    "The observation exposes project/binding/frame digests, source_regions and OCR results. "
    "Do not replace the recipe with hard-coded geometry or an independently reimplemented "
    "detector. Report real execution evidence and unresolved limitations; a file write or "
    "successful compilation alone is not a successful recognition test."
)



def project_workflow_specs() -> tuple[ActionSpec, ...]:
    return (
        ActionSpec(
            kind="project.save_current", competence="project_data", adapter_key="project_workflow",
            title=QCoreApplication.translate('AgentProjectWorkflow', "Сохранить редактируемый проект"),
            summary="Save the current Canvas/CV/Capture project through Selector's owner flow. "
                    "The output root is selected by the host; supply only a project name (any "
                    "language and spaces, no path) and "
                    "expected_revision from canvas.inspect_objects in this turn. "
                    "Returns a canonical-only saved_receipt without preparing Handoff or copying images. "
                    "Only an explicit later Code handoff prepares the user-selected originals or working copies.",
            risk_level=ActionRiskLevel.MEDIUM, permission_required=True,
            input_schema={"type": "object", "additionalProperties": False,
                          "required": ["name", "expected_revision"],
                          "properties": {"name": {"type": "string", "minLength": 1,
                                                  "maxLength": MAX_PROJECT_NAME_BYTES},
                                         "expected_revision": {"type": "string", "minLength": 64, "maxLength": 64}}},
        ),
        ActionSpec(
            kind="project.handoff_to_code", competence="codegen", adapter_key="project_workflow",
            title=QCoreApplication.translate('AgentProjectWorkflow', "Передать сохранённый проект в Code"),
            summary="Submit a generation task to the configured Code host for the exact saved "
                    "project revision. The host asks which file categories to copy; originals are the default. "
                    "Pass the owner-issued saved_receipt unchanged, including "
                    "receipt_id and identity digests; canonical_path is display-only and may be redacted. "
                    "Code consumes saved CV bindings through "
                    "automation_runtime.evaluate_project_cv. Delivery acceptance is not a completed coding turn.",
            risk_level=ActionRiskLevel.MEDIUM, permission_required=True,
            input_schema={"type": "object", "additionalProperties": False,
                          "required": ["saved_receipt", "objective", "expected_revision"],
                          "properties": {"saved_receipt": {"type": "object"},
                                         "objective": {"type": "string", "minLength": 1},
                                         "expected_revision": {"type": "string", "minLength": 64, "maxLength": 64}}},
        ),
        ActionSpec(
            kind="project.handoff_status", competence="codegen", adapter_key="project_workflow",
            title=QCoreApplication.translate('AgentProjectWorkflow', "Проверить результат Code"),
            summary="Read observed Handoff v2 evidence and the correlated managed result. "
                    "Terminal failures include bounded redacted result_details when available. "
                    "A Desktop delivery may remain unobserved.",
            risk_level=ActionRiskLevel.READ_ONLY, can_apply_directly=True,
            input_schema={"type": "object", "additionalProperties": False,
                          "required": ["saved_receipt"],
                          "properties": {"saved_receipt": {"type": "object"},
                                         "delivery_id": {"type": "string", "minLength": 1, "maxLength": 128},
                                         "dispatch_token": {"type": "string", "minLength": 32, "maxLength": 32}}},
        ),
    )


class ProjectWorkflowAgentAdapter:
    key = "project_workflow"
    competence = "project_data"

    def __init__(self, canvas_controller: Any, *, element_commands: Any) -> None:
        self.canvas = canvas_controller
        self.element_commands = element_commands
        self._prepared: dict[str, tuple[str, dict[str, Any], str, str]] = {}
        self._dispatches: dict[str, dict[str, Any]] = {}
        self._owned_deliveries: dict[str, dict[str, Any]] = {}
        self._issued_receipts: dict[str, dict[str, Any]] = {}
        self._coding_scopes: dict[str, tuple[str, Path, Any]] = {}

    def bind_coding_scope(self, *, session_id: str, output_root: Path, scope) -> str:
        """Bind an explicit host capability, not a model argument or saved preference."""
        from ide_interaction.agent_handoff_v2.coding_scope import CodingScope
        from screen_selector.selector.persistence.project_location import safe_project_path
        if not session_id or not isinstance(scope, CodingScope):
            raise ValueError("coding_scope_identity_invalid")
        scope.revalidate()
        root = safe_project_path(output_root)
        if not scope.workspace.is_relative_to(root):
            raise ValueError("coding_scope_outside_task_root")
        if len(self._coding_scopes) >= 32:
            raise ValueError("coding_scope_lease_limit")
        token = uuid.uuid4().hex
        self._coding_scopes[token] = (session_id, root, scope)
        return token

    def revoke_coding_scope(self, token: str) -> None:
        self._coding_scopes.pop(token, None)

    def _coding_scope(self, request: ActionRequest, root: Path):
        token = (getattr(request.context, "metadata", {}) or {}).get("coding_scope_lease")
        if token is None:
            return None
        record = self._coding_scopes.get(token) if isinstance(token, str) else None
        if record is None or record[:2] != (request.context.session_id, root):
            raise ValueError("coding_scope_lease_expired_or_changed")
        record[2].revalidate()
        return record[2]

    def cancel_owned_handoff(self, arguments: Mapping[str, Any]) -> bool:
        """Revoke only a managed turn issued by this adapter, even before dispatch."""
        token = str(arguments.get("dispatch_token") or "")
        dispatch = (self._dispatches.get(token) if token else
                    self._owned_deliveries.get(str(arguments.get("delivery_id") or "")))
        if set(arguments) not in ({"saved_receipt", "dispatch_token"}, {"saved_receipt", "delivery_id"}) or dispatch is None:
            return False
        try:
            record = self._receipt_record(arguments.get("saved_receipt"), Path(dispatch["root"]))
        except (ValueError, RuntimeError, OSError, KeyError):
            return False
        if dispatch["saved_receipt"] != record["receipt"]:
            return False
        cancellation = dispatch.get("cancellation")
        if cancellation is None:
            return False
        cancellation.set()
        return True

    def _remember_delivery(self, delivery_id: str, dispatch: dict[str, Any]) -> None:
        if delivery_id not in self._owned_deliveries and len(self._owned_deliveries) >= 32:
            self._owned_deliveries.pop(next(iter(self._owned_deliveries)))
        self._owned_deliveries[delivery_id] = dispatch

    def resolve_runnable_candidate(self, *, saved_receipt: Mapping[str, str],
                                   delivery_id: str, expected_sha256: str) -> dict[str, str]:
        """Resolve host file authority; model/history paths remain display-only.

        This is a local owner API, not an Agent tool. It can resolve only a
        dispatch issued by this adapter for its still-current saved project.
        The caller's digest correlates an observation; it does not grant paths.
        """
        if (not isinstance(delivery_id, str)
                or re.fullmatch(r"[0-9A-HJKMNP-TV-Z]{26}", delivery_id) is None
                or not isinstance(expected_sha256, str)
                or re.fullmatch(r"[0-9a-f]{64}", expected_sha256) is None):
            raise ValueError("candidate_identity_invalid")
        dispatch = self._owned_deliveries.get(delivery_id)
        if dispatch is None:
            raise ValueError("candidate_delivery_not_owned")
        from screen_selector.selector.persistence.project_location import safe_project_path
        root = safe_project_path(dispatch["root"])
        receipt = self._verify_receipt(saved_receipt, root)
        if receipt != dispatch["saved_receipt"]:
            raise ValueError("candidate_receipt_not_for_dispatch")
        workspace = self._handoff_workspace(receipt, root, dispatch["workspace"])
        from ide_interaction.agent_handoff_v2.control_store import ControlStore
        from ide_interaction.agent_handoff_v2.adapters import load_and_validate_delivery_bundle
        store = ControlStore()
        task = store.task_for_delivery(delivery_id)
        if (task.project_id != receipt["project_id"] or task.generation_id != receipt["generation_id"]
                or task.manifest_sha256_bytes != receipt["manifest_sha256"]):
            raise ValueError("candidate_not_for_saved_generation")
        snapshot = store.delivery_snapshot(delivery_id)
        delivery = snapshot["delivery"]
        plan = json.loads(delivery["materialization_plan_json"])
        profile = dispatch["adapter_profile_id"]
        bundle = workspace / "screph_agent_handoff" / "v2" / "deliveries" / delivery_id
        if (delivery["adapter_profile_id"] != profile
                or profile not in {"screph_code", "codex_cli_managed"}
                or safe_project_path(plan["workspace"]) != workspace
                or safe_project_path(delivery["bundle_path"]) != bundle
                or snapshot["observed_state"] != "terminal" or delivery["state"] != "terminal"
                or not snapshot["results"]):
            raise ValueError("candidate_delivery_scope_changed")
        transport, _task, _attachments = load_and_validate_delivery_bundle(
            transport_path=bundle / "transport.json", workspace=workspace, expected_task=task)
        if transport["delivery_id"] != delivery_id or transport["adapter_profile"]["id"] != profile:
            raise ValueError("candidate_transport_scope_changed")
        latest = snapshot["results"][-1]
        result = json.loads(latest["result_json"])
        if (latest["completion_status"] != "completed" or latest["result_observability"] != "runtime"
                or result.get("success") is not True):
            raise ValueError("candidate_has_no_completed_runtime_result")
        candidate = self._runnable_candidate(task, snapshot, result)
        if candidate is None or candidate["sha256"] != expected_sha256:
            raise ValueError("candidate_observation_or_bytes_changed")
        primary = safe_project_path(workspace / task.target["primary_file"])
        if str(primary) != candidate["path"]:
            raise ValueError("candidate_path_authority_changed")
        if profile == "screph_code":
            from ide_interaction.codegen.native_result_evidence import sanitize_native_execution_evidence
            native = sanitize_native_execution_evidence(result.get("native_execution"))
            request_id = result.get("request_id")
            if (not isinstance(request_id, str) or not request_id or len(request_id) > 256
                    or not native or native.get("request_id") != request_id):
                raise ValueError("candidate_native_request_not_correlated")
            primary_changes = [change for change in result["workspace_changes"]
                if isinstance(change, Mapping) and safe_project_path(change["path"]) == primary]
            if (len(primary_changes) != 1 or primary_changes[0].get("request_id") != request_id
                    or primary_changes[0].get("after_exists") is not True):
                raise ValueError("candidate_journal_request_not_correlated")
        # File freezing checks bytes again. Recheck the publication here so a
        # concurrent source edit cannot lend authority to this resolved path.
        self._verify_receipt(saved_receipt, root)
        return candidate

    def capture_turn_revision(self):
        return self.element_commands.capture_turn_revision()

    def require_turn_revision(self, revision):
        return self.element_commands.require_turn_revision(revision)

    def discard_preview_token(self, token: str) -> None:
        self._prepared.pop(token, None)

    def preview(self, request: ActionRequest, spec: ActionSpec) -> ActionResult:
        return self._dispatch(request, spec, apply=False)

    def apply(self, request: ActionRequest, spec: ActionSpec) -> ActionResult:
        return self._dispatch(request, spec, apply=True)

    def _dispatch(self, request: ActionRequest, spec: ActionSpec, *, apply: bool) -> ActionResult:
        try:
            if spec.kind == "project.handoff_status":
                return self._status(request, spec, apply=apply)
            if spec.kind not in _MUTATIONS:
                return ActionResult.unsupported_action(kind=spec.kind, competence=spec.competence, adapter_key=self.key)
            args = dict(request.input_payload or {})
            allowed = ({"name", "expected_revision"} if spec.kind == "project.save_current"
                       else {"saved_receipt", "objective", "expected_revision"})
            if set(args) != allowed:
                raise ValueError("invalid_action_arguments")
            expected = str(args.get("expected_revision") or "")
            self._require_revision(expected)
            root = self._delegated_root(request)
            coding_scope = None
            if spec.kind == "project.handoff_to_code":
                # A rendered path is not part of preview authority. Normalize
                # through the same issued identity before comparing arguments.
                args["saved_receipt"] = self._verify_receipt(args.get("saved_receipt"), root)
                coding_scope = self._coding_scope(request, root)
            if apply:
                prepared = self._prepared.pop(request.preview_token, None)
                if prepared != (spec.kind, args, str(root), expected):
                    raise ValueError("preview_expired_or_changed")
                self._require_revision(expected)
                if spec.kind == "project.save_current":
                    return self._save(spec, args, root)
                return self._handoff(spec, args, root, coding_scope=coding_scope)
            if spec.kind == "project.save_current":
                name = self._name(args)
                destination = self._destination(root, name)
                details = {"name": name, "project_root": str(destination[0]),
                           "canonical_path": str(destination[2]), "expected_revision": expected}
            else:
                receipt = self._verify_receipt(args.get("saved_receipt"), root)
                objective = checked_objective(args.get("objective"))
                details = {"saved_receipt": receipt, "objective": objective,
                           "expected_revision": expected}
                if coding_scope is not None:
                    details["code_scope"] = coding_scope.to_payload()
            token = uuid.uuid4().hex
            self._prepared[token] = (spec.kind, args, str(root), expected)
            return ActionResult(status=ActionStatus.PREVIEW, kind=spec.kind,
                                competence=spec.competence, message=QCoreApplication.translate('AgentProjectWorkflow', "Проверьте действие и подтвердите."),
                                preview_payload=details, preview_token=token,
                                requires_confirmation=True)
        except (ValueError, RuntimeError, OSError) as exc:
            return ActionResult.blocked(kind=spec.kind, competence=spec.competence,
                                        code="agent.project_workflow.rejected",
                                        message=QCoreApplication.translate('AgentProjectWorkflow', "Действие отклонено: проверьте сохранённую ревизию и рабочий проект."),
                                        details={"reason": str(exc)[:240]})

    def _require_revision(self, expected: str) -> None:
        if expected != self.element_commands.capture_turn_revision().digest:
            raise ValueError("stale_canvas_revision")

    def _delegated_root(self, request: ActionRequest) -> Path:
        metadata = getattr(request.context, "metadata", {}) or {}
        root_value = metadata.get("delegated_output_root")
        if not isinstance(root_value, str) or not root_value.strip():
            raise ValueError("host_output_root_missing")
        root = Path(root_value).expanduser().resolve(strict=False)
        if not root.is_absolute() or not root.is_dir():
            raise ValueError("host_output_root_invalid")
        return root

    @staticmethod
    def _name(args: Mapping[str, Any]) -> str:
        name = str(args.get("name") or "").strip()
        problem = project_name_problem(name)
        if problem is not None:
            raise ValueError(f"invalid_project_name: {problem}")
        return name

    def _destination(self, root: Path, name: str) -> tuple[str, str, str]:
        current_text = str(getattr(self.canvas, "current_project_file_path", "") or "").strip()
        if current_text:
            current = Path(current_text).resolve(strict=False)
            if current.is_relative_to(root) and current.stem == name and current.parent.name == "SCREPH_SOURCE_PROJECT":
                return str(current.parent.parent), name, str(current)
        project_dir = (root / name).resolve(strict=False)
        if project_dir.parent != root or project_dir.is_symlink():
            raise ValueError("project_destination_escapes_root")
        from screen_selector.selector.persistence.project_location import safe_project_path
        from screen_selector.selector.persistence.result_project_adapter import paths_for_result_project
        paths = paths_for_result_project(project_dir, name)
        canonical = safe_project_path(paths.source_project_path)
        if not canonical.is_relative_to(root):
            raise ValueError("canonical_destination_escapes_root")
        return str(project_dir), name, str(canonical)

    def _save(self, spec: ActionSpec, args: Mapping[str, Any], root: Path) -> ActionResult:
        name = self._name(args)
        destination = self._destination(root, name)
        window = getattr(self.canvas, "main_window_ref", None)
        if window is None:
            window = getattr(self.canvas, "parent", lambda: None)()
        handler = getattr(window, "action_handler", None)
        if handler is None or getattr(window, "canvas_controller", None) is not self.canvas:
            raise ValueError("selector_save_owner_unavailable")
        from screen_selector.selector.application.project_save_flow_service import save_with_current_profile
        success = save_with_current_profile(handler, default_project_dir=str(root),
                                            default_project_name=name, destination=destination,
                                            agent_mode=True)
        if not success:
            canonical = Path(destination[2])
            current = Path(str(getattr(self.canvas, "current_project_file_path", "") or "")).resolve(strict=False)
            committed = (bool(getattr(handler, "_agent_save_canonical_committed", False))
                         and canonical.is_file() and current == canonical.resolve(strict=False))
            from ai_agent.redaction import redact_context_payload
            diagnostics = getattr(handler, "_agent_save_failure_diagnostics", None)
            return ActionResult.failed(kind=spec.kind, competence=spec.competence,
                                       code="agent.project_workflow.save_failed",
                                       message=QCoreApplication.translate('AgentProjectWorkflow', "Сохранение проекта не завершилось. Проверьте диагностику Selector."),
                                       details={"canonical_committed": committed,
                                                "saved_project_path": str(canonical) if committed else "",
                                                "save_diagnostics": redact_context_payload(diagnostics).payload})
        try:
            from ide_interaction.agent_handoff_v2.snapshot.publisher import CanonicalProjectRevision
            revision = CanonicalProjectRevision.capture(Path(destination[2]))
            receipt = self._issue_saved_receipt({"canonical_path": str(revision.path),
                "project_id": revision.project_id, "canonical_sha256": revision.sha256_bytes}, root)
        except (ValueError, RuntimeError, OSError) as exc:
            # The Selector owner completed Save. A receipt for a
            # later Code action must not revoke that success or invent authority
            # for an unavailable saved revision. Preserve the publication guards.
            from ai_agent.redaction import redact_context_payload
            return ActionResult(
                status=ActionStatus.APPLIED, kind=spec.kind, competence=spec.competence,
                message=QCoreApplication.translate('AgentProjectWorkflow', "Редактируемый проект сохранён. Передача в Code недоступна; проверьте предупреждение."),
                output_payload={"canonical_committed": True, "saved_project_path": destination[2],
                                "handoff_available": False,
                                "warning": redact_context_payload({
                                    "code": "agent.project_workflow.saved_receipt_unavailable",
                                    "reason": str(exc)[:240],
                                }).payload},
            )
        return ActionResult(status=ActionStatus.APPLIED, kind=spec.kind,
                            competence=spec.competence, message=QCoreApplication.translate('AgentProjectWorkflow', "Редактируемый проект сохранён."),
                            output_payload={"canonical_committed": True, "handoff_available": True,
                                            "handoff_prepared": "generation_id" in receipt,
                                            "saved_receipt": receipt,
                                            "saved_project_path": receipt["canonical_path"]})

    @staticmethod
    def _current_receipt(path: Path, *, project_file_policy: dict | None = None) -> dict[str, str]:
        from ide_interaction.agent_handoff_v2.snapshot.publisher import (
            CanonicalProjectRevision, ensure_current_generation, validate_published_generation,
        )
        revision = CanonicalProjectRevision.capture(path)
        from utils.agent_instructions import AGENT_INSTRUCTIONS_OUTPUT_NAME
        guide = path.parent.parent / AGENT_INSTRUCTIONS_OUTPUT_NAME
        guides = (guide,) if guide.is_file() else ()
        published = validate_published_generation(
            ensure_current_generation(path, guide_paths=guides, project_file_policy=project_file_policy)
        )
        if published.manifest.canonical["sha256_bytes"] != revision.sha256_bytes:
            raise ValueError("published_generation_differs_from_saved_project")
        return {"canonical_path": str(revision.path), "project_id": revision.project_id,
                "canonical_sha256": revision.sha256_bytes,
                "generation_id": published.manifest.generation_id,
                "manifest_sha256": published.manifest_sha256_bytes}

    def _issue_saved_receipt(self, receipt: Mapping[str, str], root: Path) -> dict[str, str]:
        """Issue authority only from the owner's verified current publication."""
        if len(self._issued_receipts) >= _ISSUED_RECEIPT_LIMIT:
            # Never evict an identity still needed to cancel an owned turn.
            raise ValueError("saved_receipt_capacity_exhausted")
        from ide_interaction.agent_handoff_v2.snapshot.publisher import (
            CanonicalProjectRevision, load_current_generation, validate_published_generation,
        )
        path = Path(receipt["canonical_path"]).resolve(strict=True)
        root = root.resolve(strict=True)
        if not path.is_relative_to(root):
            raise ValueError("saved_project_outside_task_root")
        revision = CanonicalProjectRevision.capture(path)
        expected = {"canonical_path": str(path), "project_id": revision.project_id,
                    "canonical_sha256": revision.sha256_bytes}
        published = None
        if "generation_id" in receipt:
            published = validate_published_generation(load_current_generation(path))
            expected.update(generation_id=published.manifest.generation_id,
                            manifest_sha256=published.manifest_sha256_bytes)
            if published.manifest.canonical["sha256_bytes"] != revision.sha256_bytes:
                raise ValueError("saved_generation_stale")
        if dict(receipt) != expected:
            raise ValueError("saved_generation_stale")
        revision.assert_unchanged()
        issued = {"receipt_id": uuid.uuid4().hex, **expected}
        self._issued_receipts[issued["receipt_id"]] = {
            "receipt": dict(issued), "root": str(root), "published": published,
        }
        return dict(issued)

    def _receipt_record(self, raw: object, root: Path) -> dict[str, Any]:
        """Match immutable identity; never resolve a path supplied by a model."""
        if not isinstance(raw, Mapping) or set(raw) not in (_SAVED_RECEIPT_FIELDS, _GENERATION_RECEIPT_FIELDS):
            raise ValueError("saved_receipt_invalid")
        receipt_id = raw.get("receipt_id")
        if not isinstance(receipt_id, str) or re.fullmatch(r"[0-9a-f]{32}", receipt_id) is None:
            raise ValueError("saved_receipt_id_invalid")
        record = self._issued_receipts.get(receipt_id)
        if record is None or record["root"] != str(root):
            raise ValueError("saved_receipt_not_owned")
        if set(raw) != set(record["receipt"]):
            raise ValueError("saved_receipt_identity_changed")
        if any(type(raw[key]) is not str or raw[key] != record["receipt"][key]
               for key in set(record["receipt"]) - {"canonical_path"}):
            raise ValueError("saved_receipt_identity_changed")
        display_path = raw.get("canonical_path")
        if not isinstance(display_path, str) or not display_path or len(display_path) > 32768:
            raise ValueError("saved_receipt_display_invalid")
        return record

    def _verify_receipt(self, raw: object, root: Path, *, require_current_generation: bool = True) -> dict[str, str]:
        record = self._receipt_record(raw, root)
        receipt = dict(record["receipt"])
        path = Path(receipt["canonical_path"]).resolve(strict=True)
        if not path.is_relative_to(root):
            raise ValueError("saved_project_outside_task_root")
        current = Path(str(getattr(self.canvas, "current_project_file_path", "") or "")).resolve(strict=False)
        if current != path:
            raise ValueError("saved_project_not_current")
        if receipt["canonical_path"] != str(path):
            raise ValueError("saved_receipt_path_invalid")
        from ide_interaction.agent_handoff_v2.snapshot.publisher import CanonicalProjectRevision, validate_published_generation
        revision = CanonicalProjectRevision.capture(path)
        if revision.project_id != receipt["project_id"] or revision.sha256_bytes != receipt["canonical_sha256"]:
            raise ValueError("saved_canonical_stale")
        if record["published"] is not None:
            validate_published_generation(record["published"])
            if require_current_generation and {key: value for key, value in receipt.items() if key != "receipt_id"} != self._current_receipt(
                    path, project_file_policy=record["published"].manifest.project_files["policy"]):
                raise ValueError("saved_generation_stale")
        revision.assert_unchanged()
        return receipt

    def _handoff(self, spec: ActionSpec, args: Mapping[str, Any], root: Path, *, coding_scope=None) -> ActionResult:
        receipt = self._verify_receipt(args.get("saved_receipt"), root)
        objective, task_resources = objective_delivery(args.get("objective"))
        window = getattr(self.canvas, "main_window_ref", None)
        if window is None:
            window = getattr(self.canvas, "parent", lambda: None)()
        handler = getattr(window, "action_handler", None)
        if handler is None:
            raise ValueError("selector_handoff_owner_unavailable")
        from screen_selector.selector.application import code_tool_service, project_save_flow_service
        backend = code_tool_service._resolve_backend(handler)
        mode = str(getattr(backend, "mode", "") or "")
        if mode not in {"codegen", "codex_cli"}:
            raise ValueError("configured_observable_code_host_required")
        from ide_interaction.project_handoff_choice import choose_project_file_policy
        from PySide6.QtWidgets import QWidget
        project_file_policy = choose_project_file_policy(getattr(backend, "settings_manager", None),
            parent=window if isinstance(window, QWidget) else None)
        if project_file_policy is None:
            return ActionResult.blocked(kind=spec.kind, competence=spec.competence,
                code="agent.project_workflow.handoff_cancelled",
                message=QCoreApplication.translate('AgentProjectWorkflow', "Передача проекта отменена."))
        # The save receipt grants this exact canonical revision. Publication is
        # deferred until explicit Handoff and the host's actual mode choice.
        complete = self._current_receipt(Path(receipt["canonical_path"]), project_file_policy=project_file_policy)
        if {key: value for key, value in receipt.items() if key != "receipt_id"} != complete:
            receipt = self._issue_saved_receipt(complete, root)
        expected_profile = "screph_code"
        if mode == "codex_cli":
            from runtime.agent_hosts.codex.settings import use_desktop_ui
            expected_profile = ("codex_desktop" if use_desktop_ui(backend.settings_manager)
                                else "codex_cli_managed")
        path = Path(receipt["canonical_path"])
        from screen_selector.selector.persistence.project_location import resolve_project_location
        project_dir = resolve_project_location(path).workspace_root
        workspace = self._handoff_workspace(receipt, root,
            coding_scope.workspace if coding_scope is not None else
            project_save_flow_service.resolve_code_tool_workspace_dir(handler, str(project_dir)))
        guide = project_dir / "AGENT_INSTRUCTIONS.md"
        dispatch_token = uuid.uuid4().hex
        dispatch = {"saved_receipt": receipt, "root": str(root), "workspace": str(workspace),
                    "adapter_profile_id": expected_profile, "result": None,
                    "cancellation": Event() if mode == "codex_cli" else None}
        if mode == "codex_cli":
            if len(self._dispatches) >= 32:
                self._dispatches.pop(next(iter(self._dispatches)))
            self._dispatches[dispatch_token] = dispatch

        def on_dispatch(result):
            dispatch["result"] = result
            if result.accepted:
                dispatch["adapter_profile_id"] = (
                    "codex_desktop" if result.code == "desktop_draft_opened"
                    else "codex_cli_managed")

        result = code_tool_service.send_code_context(
            handler, str(project_dir), str(path), str(guide) if guide.is_file() else None,
            workspace_dir=str(workspace), explicit_request=True, objective=objective + _CV_CODE_CONTRACT,
            delivery_resources=task_resources,
            on_dispatch=on_dispatch if mode == "codex_cli" else None,
            cancelled=dispatch["cancellation"].is_set if dispatch["cancellation"] else None,
            expected_presentation=("custom" if expected_profile == "codex_cli_managed" else
                                   "desktop" if expected_profile == "codex_desktop" else None),
            **({"coding_scope": coding_scope} if coding_scope is not None else {}),
            project_file_policy=project_file_policy,
        )
        if result.status == "starting" and mode == "codex_cli":
            return ActionResult(status=ActionStatus.APPLIED, kind=spec.kind,
                                competence=spec.competence,
                                message=QCoreApplication.translate('AgentProjectWorkflow', "Code подготавливает задачу; передача ещё не подтверждена."),
                                output_payload={"dispatch_token": dispatch_token,
                                                "dispatch_status": "starting",
                                                "observed_state": "dispatching",
                                                "adapter_profile_id": expected_profile,
                                                "saved_receipt": receipt})
        self._dispatches.pop(dispatch_token, None)
        if not result.accepted or result.request_path is None:
            return ActionResult.failed(kind=spec.kind, competence=spec.competence,
                                       code="agent.project_workflow.handoff_failed",
                                       message=result.message or QCoreApplication.translate('AgentProjectWorkflow', "Задача Code не принята."),
                                       details={"dispatch_status": result.status, "dispatch_code": result.code})
        delivery_id = self._delivery_from_request(result.request_path, receipt,
                                                  expected_profile=expected_profile, workspace=workspace)
        self._remember_delivery(delivery_id, dispatch)
        return ActionResult(status=ActionStatus.APPLIED, kind=spec.kind,
                            competence=spec.competence, message=QCoreApplication.translate('AgentProjectWorkflow', "Задача передана в Code; результат ещё не подтверждён."),
                            output_payload={"delivery_id": delivery_id,
                                            "dispatch_status": result.status,
                                            "observed_state": "adapter_accepted",
                                            "adapter_profile_id": expected_profile,
                                            "saved_receipt": receipt})

    @staticmethod
    def _handoff_workspace(receipt: Mapping[str, str], root: Path, selected: str | Path) -> Path:
        """Authorize the exact declared project workspace, not its ancestors."""
        from screen_selector.selector.persistence.project_location import (
            resolve_code_project_location, safe_project_path,
        )
        workspace = safe_project_path(selected)
        if not workspace.is_dir():
            raise ValueError("handoff_workspace_unavailable")
        if not workspace.is_relative_to(root):
            # A saved source folder can be the task root while its explicit
            # SOURCE_PROJECT marker assigns working code to the result project.
            # This does not widen the receipt's task root or grant authority.
            declared = resolve_code_project_location(receipt["canonical_path"]).workspace_root
            if workspace != declared:
                raise ValueError("handoff_workspace_outside_project")
        return workspace

    @staticmethod
    def _delivery_from_request(request_path: Path, receipt: Mapping[str, str], *,
                               expected_profile: str, workspace: Path) -> str:
        from ide_interaction.agent_handoff_v2.control_store import ControlStore
        from screen_selector.selector.persistence.project_location import safe_project_path
        path = safe_project_path(request_path)
        if not path.is_file():
            raise ValueError("handoff_request_unavailable")
        context = None
        if expected_profile == "screph_code":
            from ide_interaction.codegen.session_runtime import build_codegen_session_paths
            session_id = path.parent.name
            if path != safe_project_path(build_codegen_session_paths(session_id).context_path):
                raise ValueError("handoff_request_outside_code_session")
        if expected_profile == "codex_desktop":
            delivery_id = path.stem if path.suffix == ".md" else ""
        else:
            if path.stat().st_size > 1024 * 1024:
                raise ValueError("handoff_request_too_large")
            context = json.loads(path.read_text(encoding="utf-8"))
            if expected_profile == "screph_code":
                handoff = context.get("project_handoff") if isinstance(context, dict) else None
                transport = handoff.get("transport") if isinstance(handoff, dict) else None
                delivery_id = str(transport.get("delivery_id") or "") if isinstance(transport, dict) else ""
            else:
                delivery_id = str(context.get("delivery_id") or "") if isinstance(context, dict) else ""
        if not delivery_id:
            raise ValueError("handoff_delivery_id_missing")
        store = ControlStore()
        task = store.task_for_delivery(delivery_id)
        if (task.project_id != receipt["project_id"] or task.generation_id != receipt["generation_id"]
                or task.manifest_sha256_bytes != receipt["manifest_sha256"]):
            raise ValueError("handoff_task_generation_mismatch")
        snapshot = store.delivery_snapshot(delivery_id)
        if snapshot["delivery"]["adapter_profile_id"] != expected_profile:
            raise ValueError("handoff_adapter_profile_mismatch")
        plan = json.loads(snapshot["delivery"].get("materialization_plan_json") or "{}")
        if (not isinstance(plan, dict) or not isinstance(plan.get("workspace"), str)
                or not plan["workspace"] or safe_project_path(plan["workspace"]) != workspace):
            raise ValueError("handoff_workspace_mismatch")
        bundle_transport = workspace / "screph_agent_handoff" / "v2" / "deliveries" / delivery_id / "transport.json"
        if expected_profile == "screph_code":
            # The Code mailbox is application-owned and can live outside the
            # task/project roots. Only this delivery's proven host receipt lends
            # authority to its exact session path and immutable bundle.
            accepted = False
            for evidence in snapshot.get("evidence", ()):
                if (evidence.get("kind"), evidence.get("producer"), evidence.get("strength")) != (
                        "transport_accepted", "screph-pro-agent", "host"):
                    continue
                summary = json.loads(evidence.get("summary_json") or "{}")
                if (isinstance(summary, dict) and summary.get("session_id") == session_id
                        and isinstance(summary.get("request_path"), str) and summary["request_path"]
                        and safe_project_path(summary["request_path"]) == path):
                    accepted = True
                    break
            if not accepted:
                raise ValueError("handoff_code_session_not_observed")
            handoff = context["project_handoff"]
            if (not isinstance(context.get("output_dir"), str) or not context["output_dir"]
                    or not isinstance(handoff.get("transport_path"), str) or not handoff["transport_path"]
                    or not isinstance(handoff.get("transport"), dict)
                    or safe_project_path(context["output_dir"]) != workspace
                    or safe_project_path(handoff["transport_path"]) != bundle_transport
                    or handoff.get("task") != task.to_dict()):
                raise ValueError("handoff_code_context_mismatch")
            from ide_interaction.agent_handoff_v2.adapters import load_and_validate_delivery_bundle
            load_and_validate_delivery_bundle(transport_path=bundle_transport, workspace=workspace,
                expected_task=task, expected_transport=handoff.get("transport"))
        elif expected_profile == "codex_desktop":
            if path != workspace / "screph_agent_handoff" / "v2" / "desktop_prompts" / f"{delivery_id}.md":
                raise ValueError("handoff_request_outside_adapter_root")
        elif expected_profile == "codex_cli_managed":
            if path != bundle_transport:
                raise ValueError("handoff_request_outside_adapter_root")
        else:
            raise ValueError("handoff_adapter_profile_unsupported")
        return delivery_id

    def _status(self, request: ActionRequest, spec: ActionSpec, *, apply: bool) -> ActionResult:
        try:
            fields = set(request.input_payload)
            if fields not in ({"saved_receipt", "delivery_id"},
                              {"saved_receipt", "dispatch_token"}):
                raise ValueError("invalid_status_arguments")
            root = self._delegated_root(request)
            receipt = self._verify_receipt(request.input_payload.get("saved_receipt"), root,
                                           require_current_generation=False)
            if "dispatch_token" in fields:
                return self._dispatch_status(request, spec, receipt, root, apply=apply)
            delivery_id = str(request.input_payload.get("delivery_id") or "").strip()
            if not delivery_id or len(delivery_id) > 128:
                raise ValueError("delivery_id_invalid")
            from ide_interaction.agent_handoff_v2.control_store import ControlStore
            store = ControlStore()
            task = store.task_for_delivery(delivery_id)
            if (task.project_id != receipt["project_id"] or task.generation_id != receipt["generation_id"]
                    or task.manifest_sha256_bytes != receipt["manifest_sha256"]):
                raise ValueError("delivery_not_for_saved_generation")
            snapshot = store.delivery_snapshot(delivery_id)
            latest = snapshot["results"][-1] if snapshot["results"] else None
            result = json.loads(latest["result_json"]) if latest else {}
            try:
                candidate = self._runnable_candidate(task, snapshot, result) if latest else None
            except (OSError, ValueError, KeyError, TypeError):
                candidate = None
            payload = {"delivery_id": delivery_id, "observed_state": snapshot["observed_state"],
                       "delivery_state": snapshot["delivery"]["state"],
                       "adapter_profile_id": snapshot["delivery"]["adapter_profile_id"],
                       "task_objective": str(task.objective),
                       "primary_file": str(task.target.get("primary_file") or ""),
                       "result_observed": bool(latest),
                       "completion_status": latest["completion_status"] if latest else "",
                       "result_text": str(result.get("assistant_text") or result.get("result") or "")[:16000],
                       "workspace_changes": list(result.get("workspace_changes") or [])[:32],
                       "runnable_candidate": candidate}
            if (latest and snapshot["observed_state"] == "terminal"
                    and latest["completion_status"] in {"failed", "cancelled"}):
                details = result.get("details")
                if isinstance(details, str) and details.strip():
                    from ai_agent.redaction import redact_context_payload
                    from ide_interaction.codegen.agent_core.staged_artifacts import redact_diagnostic_text
                    redacted = redact_context_payload({
                        "result_details": redact_diagnostic_text(details)}).payload
                    payload["result_details"] = redacted["result_details"][:4096]
            from ide_interaction.codegen.native_result_evidence import sanitize_native_execution_evidence
            native_execution = sanitize_native_execution_evidence(result.get("native_execution"))
            if latest and snapshot["observed_state"] == "terminal" and native_execution:
                payload["native_execution"] = native_execution
            return ActionResult(status=ActionStatus.APPLIED if apply else ActionStatus.PREVIEW,
                                kind=spec.kind, competence=spec.competence,
                                message=QCoreApplication.translate('AgentProjectWorkflow', "Статус передачи Code получен."),
                                output_payload=payload if apply else {},
                                preview_payload=payload if not apply else {})
        except (ValueError, RuntimeError, OSError, KeyError) as exc:
            return ActionResult.blocked(kind=spec.kind, competence=spec.competence,
                                        code="agent.project_workflow.status_unavailable",
                                        message=QCoreApplication.translate('AgentProjectWorkflow', "Статус этой передачи недоступен для текущего проекта."),
                                        details={"reason": str(exc)[:240]})

    def _dispatch_status(self, request: ActionRequest, spec: ActionSpec,
                         receipt: Mapping[str, str], root: Path, *, apply: bool) -> ActionResult:
        token = str(request.input_payload.get("dispatch_token") or "")
        dispatch = self._dispatches.get(token)
        if (dispatch is None or dispatch["saved_receipt"] != receipt
                or dispatch["root"] != str(root)):
            raise ValueError("dispatch_token_not_for_saved_generation")
        result = dispatch["result"]
        payload = {"dispatch_token": token, "saved_receipt": dict(receipt),
                   "adapter_profile_id": dispatch["adapter_profile_id"]}
        if result is None:
            payload.update(dispatch_status="starting", observed_state="dispatching",
                           result_observed=False, completion_status="")
        elif not result.accepted or result.request_path is None:
            payload.update(dispatch_status=result.status, observed_state="dispatch_failed",
                           dispatch_code=result.code, result_observed=False,
                           completion_status="dispatch_failed")
        else:
            delivery_id = self._delivery_from_request(
                result.request_path, receipt, expected_profile=dispatch["adapter_profile_id"],
                workspace=Path(dispatch["workspace"]))
            self._remember_delivery(delivery_id, dispatch)
            payload.update(dispatch_status=result.status, delivery_id=delivery_id,
                           observed_state="adapter_accepted", result_observed=False,
                           completion_status="")
        return ActionResult(status=ActionStatus.APPLIED if apply else ActionStatus.PREVIEW,
                            kind=spec.kind, competence=spec.competence,
                            message=QCoreApplication.translate('AgentProjectWorkflow', "Статус передачи Code получен."),
                            output_payload=payload if apply else {},
                            preview_payload=payload if not apply else {})

    @staticmethod
    def _runnable_candidate(task: Any, snapshot: Mapping[str, Any], result: Mapping[str, Any]) -> dict[str, str] | None:
        """Identify a changed primary file; execution qualification belongs to the runner."""
        if (snapshot["observed_state"] != "terminal" or not bool(result.get("success"))):
            return None
        plan = json.loads(str(snapshot["delivery"].get("materialization_plan_json") or "{}"))
        workspace_value = str(plan.get("workspace") or "")
        primary_value = str(task.target.get("primary_file") or "")
        if not workspace_value or not primary_value:
            return None
        workspace = Path(workspace_value).resolve(strict=True)
        primary = (workspace / primary_value).resolve(strict=True)
        if (not primary.is_relative_to(workspace) or not primary.is_file()
                or primary.stat().st_size > 16 * 1024 * 1024):
            return None
        changes = result.get("workspace_changes")
        with primary.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        profile = str(snapshot["delivery"].get("adapter_profile_id") or "")
        def exact_change(item):
            if profile == "codex_cli_managed":
                return item.get("after_sha256") == digest and item.get("before_sha256") != digest
            if profile != "screph_code" or type(item.get("before_exists")) is not bool:
                return False
            before, after = item.get("before"), item.get("after")
            if not isinstance(before, Mapping) or not isinstance(after, Mapping):
                return False
            before_digest, before_size = before.get("sha256_bytes"), before.get("size_bytes")
            if (not isinstance(before_digest, str) or len(before_digest) != 71
                    or not before_digest.startswith("sha256:")
                    or any(char not in "0123456789abcdef" for char in before_digest[7:])
                    or type(before_size) is not int or not 0 <= before_size <= 16 * 1024 * 1024
                    or type(after.get("size_bytes")) is not int):
                return False
            if not item["before_exists"] and (before_size != 0 or before_digest != "sha256:" + hashlib.sha256(b"").hexdigest()):
                return False
            return (after.get("sha256_bytes") == "sha256:" + digest
                    and after["size_bytes"] == primary.stat().st_size
                    and (not item["before_exists"] or before_digest != after["sha256_bytes"]))
        if not isinstance(changes, list) or not any(
            isinstance(item, Mapping)
            and str(item.get("change_status") or "")
                == ("observed_changed" if profile == "codex_cli_managed" else "applied")
            and bool(item.get("after_exists"))
            and exact_change(item)
            and Path(str(item.get("path") or "")).resolve(strict=False) == primary
            for item in changes
        ):
            return None
        return {"path": str(primary), "sha256": digest,
                "workspace": str(workspace),
                "qualification": ("observed_changed_file" if profile == "codex_cli_managed"
                                  else "changed_file_only")}
