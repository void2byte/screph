"""Reviewed preference reset through the existing stores, projections and history.

The preview contains provider defaults, never a second default configuration.
Access/account policies and local/data state are deliberately outside this operation.
"""
from __future__ import annotations

from copy import deepcopy
from contextlib import nullcontext
import hashlib
import json
from uuid import uuid4

from settings_core.stores import get_nested
from .agent_settings import is_sensitive, is_user_permission_setting, value_revision
from .agent_settings_coherence import mutation_metadata
from .application_history import prepare_projection, notify_projection
from .application_settings import ApplicationSettingsService
from .change_history import get_settings_history, settings_change
from .settings_history_contracts import OBSERVATION_KEYS, safe_key
from screph_process.messages import translate


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     allow_nan=False).encode("utf-8")).hexdigest()


# These are account/connection identities, not connection-independent preferences.
_CONNECTION_KEYS = frozenset({"codex_agent.account_profile", "llm.profiles",
                            "voice_recognition.google.google_credentials_path"})
_ACCESS_PREFIXES = ("ai_agent.policy.", "ai_agent.context.")
_ACCESS_KEYS = frozenset({
    "capture.privacy.redaction_enabled", "capture.action_cv.image_privacy_mode",
    "capture.action_cv.execute_llm_plans", "capture.action_cv.require_review_default",
    "capture.action_cv.delegate_labeling_llm", "capture.automation_context.capture_windows_ui",
    "capture.automation_context.agent_export_mode", "cv.ground_robotics.allow_external_readonly_adapters",
    "pearai.bridge_extension_consent", "codex_vscode.bridge_extension_consent",
    *(f"cv.{mode}.{key}" for mode in ("industrial", "uav", "ground_robotics")
      for key in ("allow_side_effect_steps", "require_review_before_export")),
})
_RETENTION_KEYS = frozenset({
    "capture.timeline.bound_data_delete_policy", "capture.image_series.auto_cleanup",
    "ai_agent.history.compress_images_after_days", "ai_agent.history.archive_after_days", "logging.crash_reports.keep_reports",
})

# Audited stores outside the ordinary preference operation. No contents are read.
_PRESERVED_STORES = (
    ("data_privacy_center/policies.json", "retention_policy"),
    ("local_state/selector_layout.json", "local_state"),
    ("local_state/codegen_ui.json", "local_state"),
    ("ai_assistant/workspace_state.json", "local_state"),
    ("local_state/application_test_lab_model_limits.json", "access_or_credential_policy"),
    ("local_state/application_test_lab_launch_notice.json", "navigation_observation"),
    ("cv_practice_*", "user_progress"),
    ("selector_project_metadata.json", "project_state"),
    ("selector_project_history.json", "project_state"),
    ("voice_control_config.json (standalone)", "standalone_owner"),
    ("SecureStorage / accounts / execution grants", "access_or_credential_policy"),
    ("projects / files / installed packages / models / caches / logs", "user_data"),
)


def _exclusion(spec, registry):
    if str(spec.scope) != "user":
        return str(spec.scope)
    if any(child.key.startswith(spec.key + ".") for child in registry.specs()):
        # The parent is not an atomic write; each child has its own scope row.
        return "registered_children"
    if is_sensitive(spec, registry):
        return "sensitive"
    if spec.key in _CONNECTION_KEYS:
        return "account_connection"
    if spec.key in OBSERVATION_KEYS or spec.key == "logging.crash_reports.last_prompted_session_id":
        return "navigation_observation"
    if spec.key.startswith(_ACCESS_PREFIXES) or spec.key in _ACCESS_KEYS:
        return "access_or_credential_policy"
    if spec.key in _RETENTION_KEYS or spec.key.startswith("agent_handoff.retention_"):
        return "retention_policy"
    if not safe_key(spec.key):
        return "access_or_credential_policy"
    metadata = mutation_metadata(spec.key, registry)
    if not metadata["editable"]:
        return metadata["editability_reason"]
    if is_user_permission_setting(spec.key):
        # The settings port refuses these writes, so a reset could neither
        # apply them nor restore a checkpoint that contains them.
        return "permission_preference_requires_user_ui"
    if not spec.has_default:
        raise ValueError("settings.reset.provider_default_missing")
    return None


class ApplicationSettingsReset:
    """A single-use preview belongs to one live user dialog."""

    def __init__(self, manager, host=None):
        self.manager, self.host = manager, host
        self.history = get_settings_history(manager)
        self.service = ApplicationSettingsService(manager, manager._settings_registry,
                                                  include_input_profile_fields=True)
        self.owners = {"central": self.service.central, "input": self.service.input,
                       "timeline": self.service.timeline}
        for owner in self.owners.values():
            owner.max_patch_keys = 2048
            owner.max_patch_bytes = 4 * 1024 * 1024
        self._preview = None

    def _central_revision(self):
        current = self.manager.get_all_settings()
        if _digest(self.manager._settings_service.store.load()) != _digest(current):
            raise ValueError("settings.history.owner_state_stale")
        return _digest(current)

    def _snapshot(self):
        start = self._central_revision()
        values, metadata, revisions, coverage = {}, {}, {}, []
        exclusions = [{"store_id": store, "key": "*", "reason": reason}
                      for store, reason in _PRESERVED_STORES]
        for store_id, owner in self.owners.items():
            values[store_id], metadata[store_id] = {}, {}
            for spec in owner.registry.specs():
                reason = _exclusion(spec, owner.registry)
                if reason:
                    exclusions.append({"store_id": store_id, "key": spec.key,
                                       "owner": spec.owner, "reason": reason})
                    continue
                row = owner.read(spec.key)
                if store_id == "central" and value_revision(row["value"]) != row["revision"]:
                    # A fallback default is not the actual saved value. Such a
                    # value cannot be promised an exact, validated undo.
                    raise ValueError("settings.reset.invalid_saved_value:" + spec.key)
                values[store_id][spec.key] = deepcopy(row["value"])
                metadata[store_id][spec.key] = row
                coverage.append({"store_id": store_id, "key": spec.key,
                    "label": spec.description or spec.key, "owner": spec.owner,
                    "default": deepcopy(spec.default_value()),
                    "apply_boundary": row["apply_boundary"]})
            if store_id != "central":
                # Module ports bind every leaf to their entire persisted store.
                stamps = {row["revision"] for row in metadata[store_id].values()}
                if len(stamps) != 1:
                    raise ValueError("settings.reset.preview_stale")
                revisions[store_id] = next(iter(stamps))
        if start != self._central_revision():
            raise ValueError("settings.reset.preview_stale")
        revisions["central"] = start
        def unregistered(payload, prefix=""):
            for name, value in payload.items():
                key = prefix + "." + name if prefix else name
                if self.service.central.registry.get(key) is not None:
                    continue
                if isinstance(value, dict) and value:
                    yield from unregistered(value, key)
                else:
                    yield key
        exclusions.extend({"store_id": "central", "key": key,
                           "reason": "unregistered_legacy_or_external"}
                          for key in unregistered(self.manager.get_all_settings()))
        return values, metadata, revisions, coverage, exclusions

    def prepare_reset(self):
        self._preview = None
        current, metadata, revisions, coverage, exclusions = self._snapshot()
        operations, changes, combined = {}, [], {}
        for store_id, owner in self.owners.items():
            patch = {row["key"]: row["default"] for row in coverage
                     if row["store_id"] == store_id
                     and _digest(current[store_id][row["key"]]) != _digest(row["default"])}
            if not patch:
                continue
            expected = {key: metadata[store_id][key]["revision"] for key in patch}
            before, after = owner.prepare(patch, expected)
            operations[store_id] = {"patch": patch, "revisions": expected,
                                    "before": before, "after": after}
            combined.update(after)
            for key, value in after.items():
                row = metadata[store_id].get(key, {})
                changes.append({"store_id": store_id, "key": key,
                    "label": row.get("description") or key, "before": before[key],
                    "after": value, "apply_boundary": row.get("apply_boundary", "next_input_operation")})
        prepare_projection(self.manager, self.host, combined)
        # Projection preflight may materialize a page. It must not mutate a store.
        if self._snapshot()[2] != revisions:
            raise ValueError("settings.reset.preview_stale")
        preview = {"token": uuid4().hex, "changes": changes, "coverage": coverage,
                   "exclusions": exclusions, "warnings": []}
        self._preview = (deepcopy(preview), operations, current, revisions)
        return preview

    def _check_store(self, store_id, expected):
        if store_id == "central":
            revision = self._central_revision()
        else:
            owner = self.owners[store_id]
            revision = owner.read(next(iter(owner.registry.specs())).key)["revision"]
        if revision != expected:
            raise ValueError("settings.reset.preview_stale")

    def _failed_receipt(self, store_id, operation):
        """Report persisted evidence even if the writer raised after publication."""
        receipt = {"store_id": store_id, "before": operation["before"],
                   "after": operation["after"], "persisted": None}
        try:
            if store_id == "central":
                disk = self.manager._settings_service.store.load()
                actual = {key: get_nested(disk, key) for key in operation["after"]}
                receipt["session_dirty"] = self.manager.is_dirty()
            else:
                actual = {key: self.owners[store_id].read(key)["value"]
                          for key in operation["after"]}
            keys = set(actual)
            if all(_digest(actual[key]) == _digest(operation["after"][key]) for key in keys):
                receipt["persisted"] = True
            elif all(_digest(actual[key]) == _digest(operation["before"][key]) for key in keys):
                receipt["persisted"] = False
            receipt["observed_values"] = actual
        except Exception:
            receipt["evidence_error"] = "settings.reset.persistence_unverified"
        return receipt

    def apply_reset(self, preview):
        prepared, self._preview = self._preview, None
        if prepared is None or _digest(prepared[0]) != _digest(preview):
            raise ValueError("settings.reset.preview_stale")
        public, operations, original, revisions = prepared
        if self._snapshot()[2] != revisions:
            raise ValueError("settings.reset.preview_stale")
        combined = {row["key"]: row["after"] for row in public["changes"]}
        prepare_projection(self.manager, self.host, combined)
        # Revalidate the complete plan before any checkpoint or settings write.
        for store_id, operation in operations.items():
            self._check_store(store_id, revisions[store_id])
            before, after = self.owners[store_id].prepare(operation["patch"], operation["revisions"])
            if _digest((before, after)) != _digest((operation["before"], operation["after"])):
                raise ValueError("settings.reset.preview_stale")
        if not operations:
            return {"status": "no_changes", "persisted": True, "receipts": [], "errors": [],
                    "checkpoint": None, "operation_id": "", "apply_boundaries": {}}
        # The public history writer enforces its safe-value contract. The point
        # covers precisely this reset's scope, excluding account/access policies.
        checkpoint = self.history.save_checkpoint(translate(
            "ApplicationMessages",
            "До сброса настроек по умолчанию",
        ), original)
        receipts, errors = [], []
        with settings_change(actor="user", label=translate(
            "ApplicationMessages",
            "Сброс настроек по умолчанию",
        ),
                             history=self.history) as attribution:
            for store_id, operation in operations.items():
                receipt = None
                try:
                    lock = self.manager._save_lock if store_id == "central" else nullcontext()
                    with lock:
                        self._check_store(store_id, revisions[store_id])
                        prepare_projection(self.manager, self.host, operation["after"])
                        receipt = {**self.owners[store_id].apply(operation["patch"], operation["revisions"]),
                                   "store_id": store_id}
                        if not receipt.get("persisted"):
                            receipt = {**receipt, **self._failed_receipt(store_id, operation)}
                            raise ValueError("settings.reset.persistence_failed")
                    receipt["application"] = notify_projection(self.manager, self.host, receipt["after"])
                    if receipt["application"]["applied"] == "failed":
                        raise ValueError("settings.reset.owner_notification_failed")
                except Exception as exc:
                    receipt = receipt or self._failed_receipt(store_id, operation)
                    errors.append({"store_id": store_id,
                        "code": str(exc) if isinstance(exc, ValueError) else "settings.reset.owner_failed"})
                    receipts.append(receipt)
                    break
                receipts.append(receipt)
            boundaries = {row["key"]: row["apply_boundary"] for row in public["changes"]}
            if attribution.row_ids:
                try:
                    group = next(row for row in self.history.list_changes() if row["id"] == attribution.operation_id)
                    if group["persisted"] is None:
                        errors.append({"code": "settings.reset.history_receipt_unverified"})
                    self.history.set_application(attribution.operation_id,
                        "failed" if errors else "owner_notified" if self.host else "not_verified",
                        details={"error_code": errors[0]["code"] if errors else "",
                                 "persisted": len(receipts) == len(operations)
                                    and all(row.get("persisted") is True for row in receipts),
                                 "apply_boundaries": boundaries})
                except Exception:
                    errors.append({"code": "settings.reset.history_receipt_unavailable"})
        persisted = len(receipts) == len(operations) and all(row.get("persisted") is True for row in receipts)
        any_change = any(row.get("persisted") is not False or row.get("session_dirty") for row in receipts)
        verified_live = {key for receipt in receipts
            for projection in receipt.get("application", {}).get("owner_projections", [])
            if isinstance(projection, dict) for key in projection.get("verified_live_keys", [])}
        saved_keys = {key for receipt in receipts if receipt.get("persisted") is True
                      for key in receipt.get("after", {})}
        pending = {key: ("restart_required" if boundary == "owner_notification" else boundary)
                   for key, boundary in boundaries.items() if key in saved_keys and key not in verified_live}
        if any(row.get("session_dirty") for row in receipts):
            pending["settings.session"] = "restart_required"
        return {"status": "partial" if errors and any_change else "failed" if errors else "applied",
                "persisted": persisted, "checkpoint": {"id": checkpoint["id"], "name": checkpoint["name"]},
                "operation_id": attribution.operation_id, "receipts": receipts, "errors": errors,
                "apply_boundaries": boundaries, "pending_boundaries": pending,
                "planned_stores": list(operations)}
