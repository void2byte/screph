"""Settings-owned checkpoint previews and restoration through existing owners."""
from __future__ import annotations

from copy import deepcopy
from collections.abc import Mapping
from contextlib import nullcontext
import hashlib
import json
from uuid import uuid4

from .agent_settings import AgentSettingError, is_sensitive
from .application_settings import ApplicationSettingsService
from .change_history import get_settings_history, settings_change
from .settings_history_contracts import safe_key
from .settings_projections import settings_projection_registry
from screph_process.messages import translate


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     allow_nan=False).encode("utf-8")).hexdigest()


def prepare_projection(manager, host, patch):
    settings_projection_registry.prepare(manager, patch)
    prepare = getattr(host, "prepare_agent_settings_commit", None)
    if callable(prepare):
        prepare(patch)


def notify_projection(manager, host, patch):
    """Persistence is already complete; a failed projection cannot undo it."""
    results, errors = [], []
    try:
        results.extend(settings_projection_registry.notify(manager, patch))
    except Exception:
        errors.append("owner_notification_failed")
    notify = getattr(host, "notify_agent_settings_committed", None)
    if callable(notify):
        try:
            results.append(notify(patch))
        except Exception:
            errors.append("owner_notification_failed")
    if any(isinstance(row, Mapping) and row.get("applied") == "failed" for row in results):
        errors.append("owner_notification_failed")
    return {"applied": "failed" if errors else "owner_notified" if results else "not_verified",
            "errors": errors, "owner_projections": results}


class ApplicationSettingsHistory:
    """One restore preview belongs to this live controller, never to chat history."""

    def __init__(self, manager, host=None):
        self.manager, self.host = manager, host
        self.history = get_settings_history(manager)
        self.service = ApplicationSettingsService(manager, manager._settings_registry,
                                                  include_input_profile_fields=True)
        # Checkpoints may contain many preferences; model tool patches stay bounded to 32.
        self.service.central.max_patch_keys = 2048
        self.service.central.max_patch_bytes = 4 * 1024 * 1024
        self._previews = {}

    def list_changes(self, actor="all"):
        return self.history.list_changes(actor=actor)

    def list_checkpoints(self):
        return self.history.list_checkpoints()

    def delete_checkpoint(self, checkpoint_id):
        self._previews.clear()
        return self.history.delete_checkpoint(checkpoint_id)

    def _owners(self):
        return {"central": self.service.central, "input": self.service.input,
                "timeline": self.service.timeline}

    def _snapshot(self, store_ids=None, *, skip_unavailable=False):
        # A second writer or an unsaved in-memory change cannot be silently
        # replaced by a restore prepared from this facade's cached values.
        disk = self.manager._settings_service.store.load()
        if _digest(disk) != _digest(self.manager.get_all_settings()):
            raise ValueError("settings.history.owner_state_stale")
        stores, metadata = {}, {}
        for store_id, owner in self._owners().items():
            if store_ids is not None and store_id not in store_ids:
                continue
            values, rows = {}, {}
            try:
                for spec in owner.registry.specs():
                    if str(spec.scope) != "user" or is_sensitive(spec, owner.registry):
                        continue
                    if not safe_key(spec.key):
                        continue
                    row = owner.read(spec.key)
                    if not row.get("editable", True):
                        continue
                    values[spec.key], rows[spec.key] = deepcopy(row["value"]), row
            except AgentSettingError as exc:
                if skip_unavailable and exc.code.endswith("_store_unavailable"):
                    continue
                raise
            # Registered children have their own validation/apply metadata.
            parents = set()
            for key in values:
                while "." in key:
                    key = key.rsplit(".", 1)[0]
                    parents.add(key)
            stores[store_id] = {key: value for key, value in values.items() if key not in parents}
            metadata[store_id] = {key: row for key, row in rows.items() if key not in parents}
        return stores, metadata

    def create_checkpoint(self, name, *, task_id="", skip_unavailable=False):
        """``skip_unavailable`` leaves out a store that cannot be read, and so cannot be changed either."""
        if task_id:
            for checkpoint in self.list_checkpoints():
                if checkpoint.get("task_id") == task_id:
                    return checkpoint
        stores, _ = self._snapshot(skip_unavailable=skip_unavailable)
        return self.history.save_checkpoint(name, stores, task_id=task_id)

    def prepare_restore(self, checkpoint_id):
        checkpoint = self.history.get_checkpoint(checkpoint_id)
        current, metadata = self._snapshot(checkpoint["stores"])
        operations, changes, full_patch = {}, [], {}
        for store_id, target in checkpoint["stores"].items():
            if store_id not in current or not set(target).issubset(current[store_id]):
                raise ValueError("settings.history.checkpoint_scope_changed")
            patch = {key: value for key, value in target.items()
                     if _digest(value) != _digest(current[store_id][key])}
            if not patch:
                continue
            owner = self._owners()[store_id]
            revisions = {key: metadata[store_id][key]["revision"] for key in patch}
            before, after = owner.prepare(patch, revisions)
            operations[store_id] = {"patch": patch, "revisions": revisions,
                                    "digest": _digest(current[store_id])}
            full_patch.update(after)
            for key, value in after.items():
                row = metadata[store_id].get(key, {})
                changes.append({"store_id": store_id, "key": key,
                    "label": row.get("description") or key, "before": before[key],
                    "after": value, "apply_boundary": row.get("apply_boundary", "owner_notification")})
        prepare_projection(self.manager, self.host, full_patch)
        token = uuid4().hex
        preview = {"token": token, "checkpoint": {"id": checkpoint["id"], "name": checkpoint["name"]},
                   "changes": changes, "warnings": [],
                   "overwritten_changes": [row for row in self.list_changes()
                       if str(row.get("created_at", "")) > str(checkpoint.get("created_at", ""))
                       and any(change.get("key") in full_patch for change in row.get("changes", []))]}
        self._previews = {token: (deepcopy(preview), operations, current)}
        return preview

    def restore(self, preview):
        prepared = self._previews.pop(preview.get("token", ""), None)
        if prepared is None or _digest(prepared[0]) != _digest(preview):
            raise ValueError("settings.history.preview_stale")
        public, operations, original = prepared
        current, _ = self._snapshot(original)
        if _digest(current) != _digest(original):
            raise ValueError("settings.history.preview_stale")
        combined = {change["key"]: change["after"] for change in public["changes"]}
        prepare_projection(self.manager, self.host, combined)
        receipts, errors = [], []
        with settings_change(actor="user", label=(translate(
            "ApplicationMessages",
            "Восстановление: ",
        ) + public["checkpoint"]["name"])[:256],
                             history=self.history) as attribution:
            for store_id, operation in operations.items():
                try:
                    # Earlier owner callbacks can change other stores. Recheck before each write.
                    boundary = (self.manager._settings_service.store.checked_write(self.manager.get_all_settings())
                                if store_id == "central" else nullcontext())
                    with boundary:
                        latest, _ = self._snapshot(original)
                        if _digest(latest[store_id]) != operation["digest"]:
                            raise ValueError("settings.history.preview_stale")
                        prepare_projection(self.manager, self.host, operation["patch"])
                        receipt = self._owners()[store_id].apply(operation["patch"], operation["revisions"])
                    receipt = {**receipt, "store_id": store_id}
                    receipts.append(receipt)
                    if not receipt.get("persisted"):
                        raise ValueError("settings.history.persistence_failed")
                    receipt["application"] = notify_projection(self.manager, self.host, receipt["after"])
                    if receipt["application"]["applied"] == "failed":
                        raise ValueError("settings.history.owner_notification_failed")
                except Exception as exc:
                    errors.append({"store_id": store_id,
                                   "code": exc.code if isinstance(exc, AgentSettingError) else str(exc)
                                   if isinstance(exc, ValueError) else "settings.history.owner_failed"})
                    break
            persisted = all(row.get("persisted") for row in receipts) and len(receipts) == len(operations)
            status = "partial" if errors and any(row.get("persisted") for row in receipts) else "failed" if errors else "applied"
            if attribution.row_ids:
                try:
                    applications = [row.get("application", {}).get("applied") for row in receipts]
                    self.history.set_application(attribution.operation_id,
                        "failed" if errors else "owner_notified" if "owner_notified" in applications else "not_verified",
                        details={"error_code": errors[0]["code"] if errors else ""})
                except Exception:
                    errors.append({"code": "settings.history.application_receipt_unavailable"})
                    status = "partial" if any(row.get("persisted") for row in receipts) else "failed"
        return {"status": status, "persisted": persisted, "operation_id": attribution.operation_id,
                "receipts": receipts, "errors": errors}
