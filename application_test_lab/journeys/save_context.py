"""Snapshot and restore the application's durable save destination context."""

from copy import deepcopy
from dataclasses import dataclass


FIELDS = (
    "current_project_dir", "current_project_id", "current_artifact_root_rel",
    "current_cv_result_manifest_path", "current_manifest_index",
    "current_save_profile_payload", "current_capture_context",
    "current_load_report", "current_save_diagnostics", "current_project_payload_snapshot",
)


CANVAS_FIELDS = ("current_project_file_path", "current_project_name")


@dataclass
class SaveContextSnapshot:
    """Restorable owner state for a scenario that temporarily saves a project."""

    manager: object
    canvas: object
    handler: object
    selector: object
    manager_fields: dict[str, object]
    canvas_fields: dict[str, object]
    save_profile: object
    delivery_profile: object
    exported_script_path: object

    @classmethod
    def capture(cls, ex) -> "SaveContextSnapshot":
        selector = ex.selector
        canvas = getattr(ex, "canvas", None) or selector.canvas_controller
        manager = canvas.data_manager
        handler = selector.action_handler
        delivery_state = getattr(manager, "cv_delivery_state", None)
        delivery_profile = (
            deepcopy(delivery_state.profile.to_dict())
            if delivery_state is not None and hasattr(delivery_state.profile, "to_dict")
            else None
        )
        return cls(
            manager=manager,
            canvas=canvas,
            handler=handler,
            selector=selector,
            manager_fields={name: deepcopy(getattr(manager, name)) for name in FIELDS},
            canvas_fields={name: deepcopy(getattr(canvas, name, "")) for name in CANVAS_FIELDS},
            save_profile=deepcopy(handler.get_save_profile()),
            delivery_profile=delivery_profile,
            exported_script_path=deepcopy(getattr(handler, "last_exported_script_path", None)),
        )

    def signature(self) -> dict[str, object]:
        return {
            "project_id": self.manager.current_project_id,
            "directory": self.manager.current_project_dir,
            "artifacts": self.manager.current_artifact_root_rel,
            "descriptor": getattr(self.canvas, "current_project_file_path", ""),
            "script": getattr(self.handler, "last_exported_script_path", None),
            "save_profile": repr(self.handler.get_save_profile()),
            "delivery": self.manager.cv_delivery_state.profile.to_dict(),
        }

    def restore(self) -> None:
        """Restore all owners and invalidate autosaves queued by the fixture."""
        manager = self.manager
        with manager._save_lock:
            manager._autosave_generation += 1
            # This setter also updates DataManager's profile payload. Restore
            # the captured owner fields afterwards, including an empty payload.
            self.handler.set_save_profile(deepcopy(self.save_profile), persist_user_settings=False)
            for name, value in self.manager_fields.items():
                setattr(manager, name, deepcopy(value))
            for name, value in self.canvas_fields.items():
                setattr(self.canvas, name, deepcopy(value))
            if self.delivery_profile is not None:
                manager.cv_delivery_state.restore(deepcopy(self.delivery_profile))
            self.handler.last_exported_script_path = deepcopy(self.exported_script_path)
        self.selector.refresh_project_identity()


def capture_save_context(ex) -> SaveContextSnapshot:
    """Capture a save context without binding it to a particular lifecycle."""
    snapshot = getattr(ex, "_save_context_snapshot", None)
    if snapshot is None:
        snapshot = SaveContextSnapshot.capture(ex)
        ex._save_context_snapshot = snapshot
        ex._save_context_preserved = True
        audit = getattr(ex, "audit", None)
        if audit is not None:
            audit.watch("save_destination", snapshot.signature)
    return snapshot


def preserve_save_context(ex):
    """Preserve save context and register restoration on LiveJourney lifecycles."""
    snapshot = capture_save_context(ex)
    defer = getattr(ex, "defer", None)
    if callable(defer) and not getattr(ex, "_save_context_restore_registered", False):
        ex._save_context_restore_registered = True
        defer(snapshot.restore)
    return snapshot
