"""Project-owned opaque target intent and the scoped extension service.

The catalog owns platform meaning. Persistence retains unavailable identities;
only preparing a new output resolves them against the installed catalog.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path


def validate_target_state(payload):
    if payload in (None, {}):
        return {}
    if (not isinstance(payload, dict) or type(payload.get("schema_version")) is not int
            or payload["schema_version"] != 1
            or set(payload) != {"schema_version", "selections", "active"}):
        raise ValueError("platform_target_state_invalid")
    from .platforms import normalize_selection
    selections = payload.get("selections")
    if not isinstance(selections, dict) or len(selections) > 128:
        raise ValueError("platform_target_selections_invalid")
    normalized = {}
    for key, selection in selections.items():
        if (not isinstance(key, str) or len(key) > 257 or key.count("/") != 1
                or not all(key.split("/"))):
            raise ValueError("platform_target_context_invalid")
        normalized[key] = normalize_selection(selection)
    active = payload.get("active", {})
    if not isinstance(active, dict):
        raise ValueError("platform_target_active_invalid")
    if active:
        if set(active) - {"mode", "context", "platform_id", "title", "project_consumer", "artifact_kind",
                          "guidance", "requirements", "docs_url", "custom_name", "custom_instructions"}:
            raise ValueError("platform_target_active_invalid_fields")
        for field in ("mode", "context", "platform_id", "title", "project_consumer", "artifact_kind"):
            if not isinstance(active.get(field), str) or not active[field]:
                raise ValueError("platform_target_active_invalid:" + field)
        for field in ("guidance", "docs_url", "custom_name", "custom_instructions"):
            if not isinstance(active.get(field, ""), str):
                raise ValueError("platform_target_active_invalid:" + field)
        if (len(active.get("custom_name", "")) > 120
                or len(active.get("custom_instructions", "")) > 8000
                or not isinstance(active.get("requirements"), list)
                or not all(isinstance(value, str) for value in active["requirements"])):
            raise ValueError("platform_target_active_invalid")
        key = active["mode"] + "/" + active["context"]
        selection = normalized.get(key)
        if selection is None or selection["platform_id"] != active["platform_id"]:
            raise ValueError("platform_target_selection_mismatch")
        for field in ("custom_name", "custom_instructions"):
            if active.get(field, "") != selection.get(field, ""):
                raise ValueError("platform_target_selection_mismatch")
    return {"schema_version": 1, "selections": normalized, "active": deepcopy(active)}


def describe_target(mode, context, selection=None, *, registry=None):
    from .platforms import normalize_selection, resolve_platform
    spec = resolve_platform(mode, context, selection, registry=registry)
    selected = normalize_selection(selection or {"platform_id": spec.id})
    return {
        "mode": str(getattr(mode, "value", mode)), "context": str(context),
        "platform_id": spec.id, "title": spec.title,
        "project_consumer": spec.project_consumer, "artifact_kind": spec.artifact_kind,
        "guidance": spec.guidance, "requirements": list(spec.requirements), "docs_url": spec.docs_url,
        "custom_name": selected.get("custom_name", ""),
        "custom_instructions": selected.get("custom_instructions", ""),
    }


def _state_with_target(state, description):
    state = validate_target_state(state)
    selections = deepcopy(state.get("selections", {}))
    selections[description["mode"] + "/" + description["context"]] = {
        "platform_id": description["platform_id"],
        "custom_name": description["custom_name"],
        "custom_instructions": description["custom_instructions"],
    }
    return validate_target_state({"schema_version": 1, "selections": selections, "active": description})


def target_handoff_objective(state):
    target = validate_target_state(state).get("active")
    if not target:
        return None
    return (
        "Подготовь конечную программу для точной выбранной платформы из сохранённого проекта. "
        "Прочитай полный контракт platform_target.active в canonical.json либо project.platform_target "
        "в agent_context.json и обязательный раздел целевой платформы PROJECT.md. "
        "Соблюдай все его интерфейсы, ограничения, требования и инструкции пользователя. "
        "Не заменяй выбранную платформу другим стеком; если входных данных недостаточно, "
        "явно укажи недостающие сведения и проверки. Выбранная платформа:\n"
        + json.dumps({key: target[key] for key in ("mode", "context", "platform_id", "title")}, ensure_ascii=False)
    )


def project_target_description(handler, mode):
    """Read the active target for generic owner UI without changing project state."""
    from .platforms import platform_choices
    from screen_selector.program_submode import program_submode_from_settings
    window = handler.main_window_ref
    manager = getattr(getattr(window, "canvas_controller", None), "data_manager", None)
    if manager is None or not hasattr(manager, "current_platform_target"):
        # Detached policy callers have no project owner to capture. The normal
        # save flow separately rejects an absent DataManager before writing.
        return None
    context = program_submode_from_settings(window.settings_manager, mode)
    state = validate_target_state(getattr(manager, "current_platform_target", {}))
    key = str(getattr(mode, "value", mode)) + "/" + context
    if not platform_choices(mode, context):
        if key in state.get("selections", {}):
            raise ValueError("mode_platform_catalog_unavailable")
        return None
    return describe_target(mode, context, state.get("selections", {}).get(key))


def capture_target_for_save(handler, profile, mode, *, capture=True):
    """Capture intent before canonical publication; no output/process side effects."""
    description = project_target_description(handler, mode)
    if description is None:
        return profile
    if capture:
        manager = handler.main_window_ref.canvas_controller.data_manager
        manager.current_platform_target = _state_with_target(manager.current_platform_target, description)
    return replace(profile, project_target_by_mode={
        **profile.project_target_by_mode, str(getattr(mode, "value", mode)): description["project_consumer"],
    })


class ProjectTargetService:
    """GUI-thread port retained by one plugin context, guarded on every action."""
    def __init__(self, panel, *, guard, context=None):
        self.panel = panel
        self.guard = guard
        self._context_reader = None
        if context is None:
            from screen_selector.cv.extension_policy import panel_context
            self._context_reader = lambda: panel_context(panel)
            context = panel_context(panel)
        self.mode, self.context = context

    @property
    def handler(self):
        handler = getattr(getattr(self.panel, "mw", None), "action_handler", None)
        if handler is None:
            raise ValueError("project_target_owner_unavailable")
        return handler

    @property
    def manager(self):
        return self.handler.main_window_ref.canvas_controller.data_manager

    def _admit(self, *, mutation=False):
        self.guard()
        if self._context_reader is not None and self._context_reader() != (self.mode, self.context):
            raise RuntimeError("extension_context_inactive")
        if mutation:
            blocker = getattr(getattr(self.panel, "extension_host", None), "transition_blocker", None)
            reason = blocker() if callable(blocker) else None
            if reason:
                raise RuntimeError(reason)

    def current(self):
        self._admit()
        from .platforms import resolve_platform, normalize_selection
        state = validate_target_state(getattr(self.manager, "current_platform_target", {}))
        selected = state.get("selections", {}).get(self.mode + "/" + self.context)
        # Retain a removed target so the UI can display its unavailable identity.
        if selected is not None:
            return deepcopy(selected)
        spec = resolve_platform(self.mode, self.context)
        return normalize_selection({"platform_id": spec.id})

    def location(self):
        self._admit()
        return self.mode, self.context

    def project_identity(self) -> str:
        self._admit()
        identity = getattr(self.manager, "current_project_id", None)
        if not isinstance(identity, str) or not identity:
            raise ValueError("project_target_project_identity_unavailable")
        return identity

    def describe(self):
        self._admit()
        return describe_target(self.mode, self.context, self.current())

    def catalog(self):
        """Detached finite catalog for this active context; no plugin lease escapes."""
        self._admit()
        from dataclasses import asdict
        from .platforms import platform_choices
        return [asdict(spec) for spec in platform_choices(self.mode, self.context)]

    def snapshot(self):
        """Exact project/context/target/catalog revision for reviewed consumers."""
        self._admit()
        from hashlib import sha256
        state = validate_target_state(getattr(self.manager, "current_platform_target", {}))
        payload = {"project_id": self.project_identity(), "mode": self.mode,
                   "context": self.context, "state": state, "catalog": self.catalog(),
                   "selection": self.current(), "project_generation": getattr(
                       self.handler.main_window_ref.canvas_controller, "_project_generation", None)}
        payload["revision"] = sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False,
            allow_nan=False, separators=(",", ":")).encode("utf-8")).hexdigest()
        return payload

    def describe_selection(self, selection):
        """Preflight a reviewed selection without changing project state."""
        self._admit(mutation=True)
        return describe_target(self.mode, self.context, selection)

    def select(self, selection):
        self._admit(mutation=True)
        description = describe_target(self.mode, self.context, selection)
        state = _state_with_target(getattr(self.manager, "current_platform_target", {}), description)
        if state != getattr(self.manager, "current_platform_target", {}):
            self.manager.current_platform_target = state
            self.handler.main_window_ref.mark_dirty()
            schedule = getattr(self.manager, "trigger_auto_save", None)
            if callable(schedule):
                schedule()
            refresh = getattr(self.handler, "refresh_save_profile_ui", None)
            if callable(refresh):
                refresh()
        return deepcopy(description)

    def prepare(self):
        self._admit(mutation=True)
        self.describe()
        return self.handler.save_only()

    def open_code(self):
        self._admit(mutation=True)
        self.describe()
        from screen_selector.selector.application.project_save_flow_service import save_with_current_profile
        return save_with_current_profile(
            self.handler, default_project_dir=self.handler.default_save_dir,
            explicit_handoff=True, auto_start_code_agent_override=False,
        )

    def open_package(self, path):
        """Open an owner-published package after the plugin's explicit action.

        The exporter validates its receipt and evidence; this port only admits
        the active context and delegates code workspace opening to its owner.
        """
        self._admit(mutation=True)
        self.describe()
        root = Path(path).expanduser()
        if not root.is_absolute() or root.is_symlink() or not root.is_dir():
            raise ValueError("platform_package_directory_unavailable")
        root = root.resolve(strict=True)
        from screen_selector.selector.application.code_tool_service import launch_code_tool
        return launch_code_tool(self.handler, str(root), workspace_dir=str(root), for_generation=False)
