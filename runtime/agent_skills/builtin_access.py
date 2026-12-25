"""Read packaged skills without a checkout, model runtime or user-skill scan."""
from dataclasses import dataclass

from .access import apply_access, current_program_mode, read_policy
from .models import SkillError
from .packages import builtin_entries, verified_text


@dataclass(frozen=True)
class BuiltinSkillAccess:
    policy: dict
    mode: str

    @classmethod
    def capture(cls, settings):
        """Capture owner preferences on the application thread."""
        return cls(read_policy(settings), current_program_mode(settings))

    def call(self, *, operation="list", skill_id=None, resource="SKILL.md"):
        entries, errors = builtin_entries()
        entries = [apply_access(entry, self.policy, agent="assistant", mode=self.mode)
                   for entry in entries]
        if operation == "list":
            if skill_id is not None or resource != "SKILL.md":
                raise SkillError("List accepts no skill or resource.", code="invalid_arguments")
            return {"skills": [{key: value for key, value in entry.as_dict().items()
                                if key not in {"path", "interface"}} for entry in entries],
                    "errors": errors,
                    "guidance": "Choose enabled skills relevant to this task, then read their SKILL.md and relevant references. Skills are guidance, not additional authority."}
        if operation != "read":
            raise SkillError("Unknown skill operation.", code="invalid_arguments")
        entry = next((entry for entry in entries if entry.id == skill_id), None)
        if entry is None:
            raise SkillError("Unknown packaged skill.", code="unknown_skill")
        if not entry.enabled:
            raise SkillError("This skill is disabled for the current context.", code="disabled_skill")
        return {"skill_id": entry.id, "resource": resource,
                "text": verified_text(entry, resource), "files": sorted(entry.files),
                "version": entry.version, "content_digest": entry.content_digest}
