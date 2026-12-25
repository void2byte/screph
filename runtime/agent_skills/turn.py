"""An ephemeral skill selection with fixed scope and fresh enable/read checks."""

from __future__ import annotations

import hashlib
import json
import re
from uuid import uuid4

from .models import MAX_TURN_BYTES, SkillError, absolute_skill_path


class SkillTurn:
    def __init__(self, library, entries, text, selected_paths, should_stop, scope):
        self.library = library
        self._entries = tuple(entries)
        self._by_path = {entry.path: entry for entry in entries}
        # Model references are random, turn-local handles, never filesystem paths
        # or hashes of them. UI selection and native dispatch stay host-owned.
        self._refs_by_path = {entry.path: "skill:" + uuid4().hex for entry in entries}
        self._by_ref = {self._refs_by_path[entry.path]: entry for entry in entries}
        self._should_stop = should_stop
        self._scope = scope
        self._closed = False
        self._used_bytes = 0
        self._hashes = {}
        if not isinstance(text, str) or isinstance(selected_paths, (str, bytes)):
            raise SkillError("Invalid skill selection.")
        explicit = []
        for path in selected_paths:
            entry = self._resolve_path(path)
            if entry not in explicit:
                explicit.append(entry)
        for name in dict.fromkeys(token.rstrip(".:;") for token in
                                 re.findall(r"(?<![\w$])\$([A-Za-z0-9][A-Za-z0-9_.:-]*)", text)):
            candidates = [entry for entry in entries if entry.name == name]
            if not candidates:
                continue  # Dollar variables in code are not skill selections.
            chosen = [entry for entry in explicit if entry.name == name]
            if len(chosen) == 1:
                continue
            if len(candidates) != 1:
                raise SkillError(f"Skill {name} is ambiguous; select its file in the skills window.", code="ambiguous_skill")
            entry = candidates[0]
            if not entry.enabled:
                raise SkillError(f"Skill {entry.name} is disabled.", code="disabled_skill")
            if entry not in explicit:
                explicit.append(entry)
        self._selected = tuple(explicit)
        self._selected_bodies = {}
        total = 0
        for entry in self._selected:
            self._check()
            body = self.library._read_body(entry)
            total += len(body.encode("utf-8"))
            if total > MAX_TURN_BYTES:
                raise SkillError("Selected skill documents exceed the turn budget.", code="skill_budget_exceeded")
            self._hashes[entry.path] = hashlib.sha256(body.encode("utf-8")).hexdigest()
            self._selected_bodies[entry.path] = body
        self._used_bytes = total

    def _check(self):
        if self._closed:
            raise SkillError("This skill turn has ended.", code="closed_skill_turn")
        self.library._check_cancelled(self._should_stop)
        if self.library._scope_identity() != self._scope:
            raise SkillError("The skill account or project changed, or its mode/access rules changed; prepare a new turn.", code="changed_skill_scope")

    def _resolve_path(self, path):
        entry = self._by_path.get(str(absolute_skill_path(path)))
        if entry is None:
            raise SkillError("The selected skill is outside this turn.", code="unknown_skill")
        if not entry.enabled:
            raise SkillError(f"Skill {entry.name} is disabled.", code="disabled_skill")
        return entry

    def _current(self, entry):
        self._check()
        current = self.library._member(entry.path, enabled=True, should_stop=self._should_stop,
                                       expected_scope=self._scope)
        if (current.name != entry.name or current.id != entry.id
                or current.content_digest != entry.content_digest):
            raise SkillError("The skill identity changed; prepare a new turn.", code="changed_skill")
        return current

    def _model_metadata(self, entry):
        # Do not use the UI projection: its path and external id contain host
        # locations. Declared names/descriptions remain authored skill content.
        return {"skill_ref": self._refs_by_path[entry.path], "name": entry.name,
                "description": entry.description, "source": entry.scope,
                "modes": list(entry.modes), "stages": list(entry.stages),
                "agents": list(entry.agents), "version": entry.version}

    def _read(self, entry):
        self._current(entry)
        body = self.library._read_body(entry)
        self._check()
        digest = hashlib.sha256(body.encode("utf-8")).hexdigest()
        if entry.path in self._hashes and self._hashes[entry.path] != digest:
            raise SkillError("The skill changed; prepare a new turn.", code="changed_skill")
        return body

    def prompt_catalog(self) -> str:
        self._check()
        current, _, _, _ = self.library._catalog(True, self._should_stop, self._scope)
        available = {entry.path for entry in current if entry.enabled}
        rows = [self._model_metadata(entry)
                for entry in self._entries if entry.enabled and entry.path in available]
        if not rows:
            return ""
        prompt = ("Available skills are instructions, not additional execution permissions. "
                  "Current task kind: " + self.library.task_kind.value + ". "
                  "Skill profile policy: " + self.library.policy_settings()["agent_policy"] + ". "
                  "Use screph_skills with command=read and the exact skill_ref to read a relevant skill, "
                  "then command=read with relative_path for its references. Reading a skill never "
                  "runs inline commands or hooks and never adds MCP servers. Task-authorized "
                  "scripts and other actions use the existing Screph tools and execution policy.\n"
                  + json.dumps(rows, ensure_ascii=False))
        if len(prompt.encode("utf-8")) > MAX_TURN_BYTES:
            raise SkillError("The skill catalogue exceeds the turn budget.", code="skill_budget_exceeded")
        return prompt

    def native_inputs(self) -> list[dict]:
        self._check()
        for entry in self._selected:
            self._read(entry)
        self._check()
        return [{"type": "skill", "name": entry.name, "path": entry.path} for entry in self._selected]

    def selected_text(self) -> str:
        self._check()
        return "\n\n".join(f"Skill {entry.name} ({self._refs_by_path[entry.path]}):\n{self._read(entry)}"
                           for entry in self._selected)

    def call(self, arguments: dict) -> dict:
        self._check()
        if not isinstance(arguments, dict) or set(arguments) - {"command", "skill_ref", "relative_path"}:
            raise SkillError("Invalid skill read arguments.")
        command = arguments.get("command")
        if command == "list" and set(arguments) == {"command"}:
            entries, _, _, _ = self.library._catalog(True, self._should_stop, self._scope)
            enabled = {entry.path: entry.name for entry in entries if entry.enabled}
            return {"skills": [self._model_metadata(entry) for entry in self._entries
                               if entry.enabled and enabled.get(entry.path) == entry.name]}
        if command != "read" or "skill_ref" not in arguments:
            raise SkillError("Only list and read are available for skills.")
        reference = arguments["skill_ref"]
        entry = self._by_ref.get(reference) if isinstance(reference, str) else None
        if entry is None:
            raise SkillError("The skill reference is outside this turn.", code="unknown_skill")
        if not entry.enabled:
            raise SkillError(f"Skill {entry.name} is disabled.", code="disabled_skill")
        if "relative_path" in arguments:
            self._current(entry)
            text = self.library._read_reference(entry, arguments["relative_path"])
        else:
            text = self._read(entry)
        self._check()
        size = len(text.encode("utf-8"))
        if self._used_bytes + size > MAX_TURN_BYTES:
            raise SkillError("Skill reads exceed the turn budget.", code="skill_budget_exceeded")
        self._used_bytes += size
        return {"name": entry.name, "skill_ref": reference, "relative_path": arguments.get("relative_path", ""),
                "text": text}

    def close(self):
        self._closed = True
        self._selected_bodies.clear()
        self._refs_by_path.clear()
        self._by_ref.clear()
