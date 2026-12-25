"""Native Codex discovery/preferences and safe documents shared by both engines."""

from __future__ import annotations

import json
import hashlib
import os
from copy import deepcopy
from dataclasses import replace
from pathlib import Path, PureWindowsPath

from .models import (MAX_INVENTORY_BYTES, MAX_SKILLS, SkillEntry, SkillError,
                     absolute_skill_path, read_text)
from .access import apply_access, current_program_mode, read_policy
from .packages import BUILTIN_ROOT, builtin_entries, document_metadata, verified_text, with_metadata
from .settings_schema import AGENTS, MODES, get_agent_skills_provider, valid_rule
from .task_kind import TaskKind, skill_agent_for_task, task_kind_for_agent


class SkillLibrary:
    def __init__(self, settings_manager, project_path: str = "", backend: str = "codex",
                 *, agent: str = "assistant", program_mode: str | None = None,
                 task_kind: TaskKind | str | None = None):
        # Widget construction does not start SDKs, processes or account probes.
        self.settings_manager = settings_manager
        self.project_path = project_path
        self.backend = backend
        if agent not in AGENTS or program_mode is not None and program_mode not in MODES:
            raise SkillError("Invalid skill consumer context.")
        self.agent = agent
        try:
            self.task_kind = task_kind_for_agent(agent) if task_kind is None else TaskKind(task_kind)
        except ValueError as exc:
            raise SkillError("Invalid skill task kind.") from exc
        self.program_mode = program_mode

    def _mode(self):
        return self.program_mode if self.program_mode is not None else current_program_mode(self.settings_manager)

    def policy_settings(self):
        reload_settings = getattr(self.settings_manager, "reload_if_changed", None)
        if callable(reload_settings):
            reload_settings()
        return read_policy(self.settings_manager)

    def set_policy(self, key, value):
        specs = {spec.key.removeprefix("agent_skills."): spec for spec in get_agent_skills_provider().specs}
        if key not in specs or self.settings_manager is None:
            raise SkillError("Skill preferences are unavailable.", code="invalid_skill_preferences")
        try:
            specs[key].validate(value)
        except (ValueError, TypeError) as exc:
            raise SkillError("Invalid skill preference.", code="invalid_skill_preferences") from exc
        if self.settings_manager.set_setting(specs[key].key, deepcopy(value)) is False:
            raise SkillError("Cannot save skill preferences.", code="skill_preferences_unavailable")

    def get_rule(self, skill_id):
        return deepcopy(self.policy_settings()["rules"].get(skill_id, {}))

    def set_rule(self, skill_id, rule):
        if not valid_rule(rule):
            raise SkillError("Invalid skill rule.", code="invalid_skill_preferences")
        rules = self.policy_settings()["rules"]
        rules[skill_id] = deepcopy(rule)
        self.set_policy("rules", rules)

    def reset_rule(self, skill_id):
        rules = self.policy_settings()["rules"]
        rules.pop(skill_id, None)
        self.set_policy("rules", rules)

    def _profile(self):
        from runtime.agent_hosts.codex.account_profile import selected_account_profile
        return selected_account_profile(self.settings_manager)

    def user_root(self) -> Path:
        return self._profile().home / "skills"

    def _cwd(self, profile) -> Path:
        if self.project_path:
            path = Path(self.project_path).expanduser().resolve()
            if not path.exists():
                raise SkillError("The selected project is unavailable.", code="project_unavailable")
            return path if path.is_dir() else path.parent
        return profile.home / "work"

    def _connect(self, profile, should_stop=None):
        from runtime.dependencies.codex import selected_executable
        from runtime.agent_hosts.codex.service import connect
        return connect(executable=selected_executable(self.settings_manager), home=profile.home,
                       role="skills", inherit_user_config=profile.inherit_user_config,
                       cancelled=should_stop)

    def _scope_identity(self, profile=None, cwd=None):
        policy = self.policy_settings()
        profile = profile or self._profile()
        cwd = cwd or self._cwd(profile)
        return (str(profile.home.resolve()), profile.inherit_user_config, str(cwd.resolve()),
                self.agent, self.task_kind.value, self._mode(), hashlib.sha256(json.dumps(
                    policy, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest())

    def _native_entries(self, client, cwd, force_reload, should_stop=None):
        result = client.request("skills/list", {"cwds": [str(cwd)], "forceReload": force_reload},
                                cancelled=should_stop)
        if len(json.dumps(result, ensure_ascii=False).encode("utf-8")) > MAX_INVENTORY_BYTES:
            raise SkillError("The skills inventory exceeds its size limit.", code="inventory_too_large")
        data = result.get("data")
        if not isinstance(data, list) or len(data) != 1 or not isinstance(data[0], dict):
            raise SkillError("Invalid native skills inventory.", code="invalid_inventory")
        entry = data[0]
        rows = entry.get("skills")
        if not isinstance(rows, list) or len(rows) > MAX_SKILLS:
            raise SkillError("The skills inventory exceeds its entry limit.", code="inventory_too_large")
        errors = entry.get("errors", [])
        if not isinstance(errors, list) or len(errors) > MAX_SKILLS:
            raise SkillError("Invalid native skill errors.", code="invalid_inventory")
        normalized = []
        seen = set()
        for row in rows:
            if not isinstance(row, dict):
                raise SkillError("Invalid native skill metadata.", code="invalid_inventory")
            name, description, enabled = row.get("name"), row.get("description"), row.get("enabled")
            scope = row.get("scope")
            if (not isinstance(name, str) or not 0 < len(name) <= 128
                    or any(c in name for c in "\x00\r\n")
                    or not isinstance(description, str) or len(description) > 8192
                    or type(enabled) is not bool or scope not in {"repo", "user", "system", "admin"}):
                raise SkillError("Invalid native skill metadata.", code="invalid_inventory")
            path = str(absolute_skill_path(row.get("path")))
            if path in seen:
                continue
            seen.add(path)
            interface = row.get("interface") or {}
            if not isinstance(interface, dict):
                raise SkillError("Invalid skill interface.", code="invalid_inventory")
            interface = {key: value for key, value in interface.items()
                         if key in {"displayName", "shortDescription", "defaultPrompt"}
                         and isinstance(value, str) and len(value) <= 8192}
            normalized.append(SkillEntry(name, description, path, scope, enabled, interface))
        messages = [str(row.get("message", "Invalid skill"))[:512]
                    if isinstance(row, dict) else "Invalid skill" for row in errors]
        return normalized, messages

    def _catalog(self, force_reload=True, should_stop=None, expected_scope=None):
        entries, errors, roots, source = self._discover(force_reload, should_stop, expected_scope)
        classified = []
        for entry in entries:
            try:
                classified.append(with_metadata(entry))
            except SkillError as exc:
                errors.append(f"Skill {entry.name}: {exc.code}")
                classified.append(replace(entry, id=entry.path, access_reason="invalid_metadata"))
        builtins, builtin_errors = builtin_entries()
        roots.append(str(BUILTIN_ROOT))
        errors.extend(builtin_errors)
        seen = {entry.path for entry in builtins}
        entries = [entry for entry in classified if entry.path not in seen] + builtins
        if len(entries) > MAX_SKILLS:
            raise SkillError("The combined skills inventory exceeds its limit.", code="inventory_too_large")
        self._check_cancelled(should_stop)
        if expected_scope is not None and self._scope_identity() != expected_scope:
            raise SkillError("The skill scope or program mode changed; prepare a new turn.", code="changed_skill_scope")
        policy = self.policy_settings()
        return ([apply_access(entry, policy, agent=skill_agent_for_task(self.task_kind), mode=self._mode()) for entry in entries],
                errors, roots, source)

    def _discover(self, force_reload=True, should_stop=None, expected_scope=None):
        if type(force_reload) is not bool:
            raise SkillError("force_reload must be a boolean.")
        self._check_cancelled(should_stop)
        self.policy_settings()  # Refresh cross-process preferences before resolving account/mode.
        profile = self._profile()
        cwd = self._cwd(profile)
        if expected_scope is not None and self._scope_identity(profile, cwd) != expected_scope:
            raise SkillError("The skill account or project changed; prepare a new turn.", code="changed_skill_scope")
        roots = [str(profile.home / "skills")]
        if self.project_path:
            roots += [str(cwd / ".agents" / "skills"), str(cwd / ".codex" / "skills")]
        if self.backend == "custom":
            entries, errors = self._local_entries(profile, cwd, should_stop)
            return entries, errors, roots, "local"
        try:
            client = self._connect(profile, should_stop)
        except Exception as exc:
            if getattr(exc, "code", "") not in {"runtime_unavailable", "runtime_disabled"}:
                raise
            entries, errors = self._local_entries(profile, cwd, should_stop)
            return entries, ["Native Codex discovery unavailable; showing local SKILL.md files.", *errors], roots, "local_openhands"
        try:
            entries, errors = self._native_entries(client, cwd, force_reload, should_stop)
            return entries, errors, roots, "codex"
        finally:
            client.close()

    def _local_entries(self, profile, cwd, should_stop=None):
        # This explicit metadata fallback does not select an inference engine.
        roots = [(profile.home / "skills", "user")]
        if self.project_path:
            roots.extend(((cwd / ".agents" / "skills", "repo"), (cwd / ".codex" / "skills", "repo")))
        entries, errors = [], []
        disabled_paths, disabled_names = self._local_disabled(profile)
        seen, visited = set(), 0
        for root, scope in roots:
            if not root.is_dir():
                continue
            for directory, directories, files in os.walk(root, followlinks=False):
                self._check_cancelled(should_stop)
                visited += 1
                if visited > 1024 or len(entries) >= MAX_SKILLS:
                    raise SkillError("The local skills inventory exceeds its limit.", code="inventory_too_large")
                directories[:] = sorted(d for d in directories if d not in {"scripts", "references", "assets", ".git"})
                if "SKILL.md" not in files:
                    continue
                path = (Path(directory) / "SKILL.md").resolve()
                if not path.is_relative_to(root.resolve()) or str(path) in seen:
                    continue
                seen.add(str(path))
                try:
                    name, description = document_metadata(path)
                    enabled = str(path) not in disabled_paths and name not in disabled_names
                    entries.append(SkillEntry(name, description, str(path), scope, enabled,
                                              native_toggle_supported=False))
                except Exception as exc:
                    errors.append(f"Cannot load skill {path.parent.name}: {type(exc).__name__}")
        return entries, errors

    @staticmethod
    def _local_disabled(profile):
        """Read the existing native preference store; never invent a second one."""
        import tomllib
        config_path = profile.home / "config.toml"
        if not config_path.is_file():
            return set(), set()
        try:
            config = tomllib.loads(read_text(config_path))
            entries = config.get("skills", {}).get("config", [])
            if not isinstance(entries, list) or len(entries) > MAX_SKILLS:
                raise ValueError()
            paths, names = set(), set()
            for entry in entries:
                if isinstance(entry, dict) and entry.get("enabled") is False:
                    if isinstance(entry.get("path"), str):
                        paths.add(str(absolute_skill_path(entry["path"])))
                    if isinstance(entry.get("name"), str):
                        names.add(entry["name"])
            return paths, names
        except (ValueError, SkillError, TypeError, AttributeError) as exc:
            raise SkillError("Cannot read native skill preferences.", code="invalid_skill_preferences") from exc

    @staticmethod
    def _check_cancelled(should_stop):
        if should_stop and should_stop():
            raise SkillError("Skill access was cancelled.", code="cancelled")

    def list_skills(self, force_reload: bool = True) -> dict:
        entries, errors, roots, source = self._catalog(force_reload)
        return {"skills": [entry.as_dict() for entry in entries], "errors": errors,
                "roots": roots, "source": source, "agent": self.agent, "program_mode": self._mode(),
                "task_kind": self.task_kind.value,
                "task_profile_policy": self.policy_settings()["agent_policy"],
                "can_create": any(e.name == "skill-creator" and e.enabled for e in entries)}

    def set_enabled(self, path: str, enabled: bool):
        if type(enabled) is not bool:
            raise SkillError("Skill availability must be a boolean.")
        selected = absolute_skill_path(path)
        if selected.is_relative_to(BUILTIN_ROOT.resolve()):
            entry = self._member(str(selected))
            if entry.scope != "builtin":
                raise SkillError("Unknown builtin skill.", code="unknown_skill")
            self.set_rule(entry.id, {**self.get_rule(entry.id), "enabled": enabled})
            return
        profile = self._profile()
        try:
            client = self._connect(profile)
        except Exception as exc:
            if getattr(exc, "code", "") in {"runtime_unavailable", "runtime_disabled"}:
                raise SkillError("Changing availability requires the selected native Codex runtime.",
                                 code="skill_preferences_unavailable") from exc
            raise
        try:
            entries, _ = self._native_entries(client, self._cwd(profile), True)
            if str(selected) not in {entry.path for entry in entries}:
                raise SkillError("The selected skill is outside this inventory.", code="unknown_skill")
            client.request("skills/config/write", {"path": str(selected), "enabled": enabled})
        finally:
            client.close()

    def _member(self, path, *, enabled=False, should_stop=None, expected_scope=None):
        selected = str(absolute_skill_path(path))
        entries, _, _, _ = self._catalog(True, should_stop, expected_scope)
        entry = next((entry for entry in entries if entry.path == selected), None)
        if entry is None:
            raise SkillError("The selected skill is outside this inventory.", code="unknown_skill")
        if enabled and not entry.enabled:
            raise SkillError(f"Skill {entry.name} is disabled.", code="disabled_skill")
        return entry

    def read_skill(self, path: str) -> str:
        entry = self._member(path, enabled=True)
        return self._read_body(entry)

    def preview_skill(self, path: str) -> str:
        """Human settings preview only; never bound to a model tool."""
        return self._read_body(self._member(path))

    @staticmethod
    def _read_body(entry):
        return verified_text(entry, "SKILL.md")

    def read_reference(self, path: str, relative_path: str) -> str:
        entry = self._member(path, enabled=True)
        return self._read_reference(entry, relative_path)

    @staticmethod
    def _read_reference(entry, relative_path):
        if (not isinstance(relative_path, str) or not 0 < len(relative_path) <= 4096
                or any(c in relative_path for c in "\x00\r\n:")
                or Path(relative_path).is_absolute() or PureWindowsPath(relative_path).anchor
                or any(part == ".." for part in relative_path.replace("\\", "/").split("/"))):
            raise SkillError("References must use a relative path within the skill.", code="invalid_reference")
        root = Path(entry.path).parent.resolve()
        candidate = (root / relative_path).resolve()
        if not candidate.is_relative_to(root) or not candidate.is_file():
            raise SkillError("The reference is outside the skill or unavailable.", code="invalid_reference")
        return verified_text(entry, candidate.relative_to(root).as_posix())

    def prepare_turn(self, text: str, selected_paths=(), should_stop=None):
        from .turn import SkillTurn
        scope = self._scope_identity()
        entries, _, _, _ = self._catalog(True, should_stop, scope)
        return SkillTurn(self, entries, text, selected_paths, should_stop, scope)
