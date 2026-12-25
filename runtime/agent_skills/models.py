"""Data and limits independent of Qt, inference and filesystem execution."""

from dataclasses import dataclass, field
from pathlib import Path

MAX_FILE_BYTES = 64 * 1024
MAX_INVENTORY_BYTES = 1024 * 1024
MAX_SKILLS = 256
MAX_TURN_BYTES = 256 * 1024


class SkillError(RuntimeError):
    def __init__(self, message: str, *, code: str = "invalid_skill"):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class SkillEntry:
    name: str
    description: str
    path: str
    scope: str
    enabled: bool
    interface: dict = field(default_factory=dict)
    id: str = ""
    modes: tuple[str, ...] = ()
    stages: tuple[str, ...] = ()
    agents: tuple[str, ...] = ()
    source_enabled: bool = True
    access_reason: str = "available"
    effective_modes: tuple[str, ...] = ()
    effective_agents: tuple[str, ...] = ()
    version: str = ""
    content_digest: str = ""
    files: dict = field(default_factory=dict)
    native_toggle_supported: bool = True

    def as_dict(self):
        return {"name": self.name, "description": self.description, "path": self.path,
                "scope": self.scope, "source": self.scope, "enabled": self.enabled,
                "interface": dict(self.interface), "id": self.id or self.path,
                "modes": list(self.modes), "stages": list(self.stages), "agents": list(self.agents),
                "source_enabled": self.source_enabled, "access_reason": self.access_reason,
                "effective_modes": list(self.effective_modes), "effective_agents": list(self.effective_agents),
                "version": self.version, "content_digest": self.content_digest,
                "native_toggle_supported": self.native_toggle_supported}


def absolute_skill_path(raw: str) -> Path:
    if (not isinstance(raw, str) or not 0 < len(raw) <= 4096
            or any(c in raw for c in "\x00\r\n") or not Path(raw).is_absolute()
            or Path(raw).name.lower() != "skill.md"):
        raise SkillError("Select an absolute SKILL.md path.")
    path = Path(raw)
    if path.is_symlink():
        raise SkillError("SKILL.md cannot redirect outside its skill directory.", code="invalid_skill")
    return path.resolve()


def read_text(path: Path) -> str:
    """Read bounded UTF-8 documents without executing their contents."""
    return read_document(path)[0]


def read_document(path: Path) -> tuple[str, bytes]:
    """Return text and the exact bounded bytes used for integrity checks."""
    try:
        with path.open("rb") as stream:
            data = stream.read(MAX_FILE_BYTES + 1)
    except OSError as exc:
        raise SkillError("Cannot read the skill document.", code="unreadable_skill") from exc
    if len(data) > MAX_FILE_BYTES:
        raise SkillError("Skill documents must not exceed 64 KiB.", code="skill_too_large")
    if b"\x00" in data:
        raise SkillError("Skill documents must be text.", code="binary_skill")
    try:
        return data.decode("utf-8-sig"), data
    except UnicodeError as exc:
        raise SkillError("Skill documents must use UTF-8.", code="binary_skill") from exc
