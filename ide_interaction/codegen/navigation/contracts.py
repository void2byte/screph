"""Qt-free addresses. Labels, geometry and numeric display IDs are not identity."""
from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import json
from pathlib import PurePosixPath


KINDS = frozenset({"element", "feature", "edge", "dataset", "dataset_version",
                   "model", "cv_run", "cv_output", "presentation", "operation"})


@dataclass(frozen=True)
class ObjectRef:
    project_id: str
    kind: str
    object_id: str
    revision: str = ""

    def __post_init__(self):
        if not self.project_id or self.kind not in KINDS or not self.object_id:
            raise ValueError("A navigation object requires project, kind and owner identity")
        if any(len(value) > 2048 for value in (self.project_id, self.object_id, self.revision)):
            raise ValueError("Object identity exceeds navigation limits")

    @property
    def key(self) -> str:
        return json.dumps((self.project_id, self.kind, self.object_id, self.revision),
                          ensure_ascii=False, separators=(",", ":"))

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, value: dict) -> ObjectRef:
        if not isinstance(value, dict) or set(value) - {"project_id", "kind", "object_id", "revision"}:
            raise ValueError("Invalid object reference")
        if any(not isinstance(item, str) for item in value.values()):
            raise ValueError("Object identity fields must be strings")
        return cls(**value)


@dataclass(frozen=True)
class OwnedSource:
    """A frozen owner document; it is never a workspace file."""
    kind: str
    title: str
    text: str
    contract_digest: str = ""

    def __post_init__(self):
        if self.kind not in {"python_code", "ai_request"} or len(self.text.encode("utf-8")) > 65536:
            raise ValueError("Unsupported or oversized owner source")


@dataclass(frozen=True)
class ObjectNode:
    ref: ObjectRef
    label: str
    parent_key: str = ""
    aliases: tuple[str, ...] = ()
    detail: str = ""
    can_reveal: bool = True
    related_keys: tuple[str, ...] = ()
    owned_source: OwnedSource | None = None

    @property
    def key(self) -> str:
        return self.ref.key

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, value: dict) -> ObjectNode:
        return cls(ObjectRef.from_dict(value["ref"]), str(value["label"]),
                   str(value.get("parent_key", "")), tuple(value.get("aliases", ())),
                   str(value.get("detail", "")), bool(value.get("can_reveal", True)),
                   tuple(value.get("related_keys", ())),
                   OwnedSource(**value["owned_source"]) if value.get("owned_source") else None)


@dataclass(frozen=True)
class SourceRange:
    """One-based lines and UTF-16 columns, with an exclusive end."""
    start_line: int
    start_column: int
    end_line: int
    end_column: int

    def __post_init__(self):
        values = (self.start_line, self.start_column, self.end_line, self.end_column)
        if any(type(value) is not int or value < 1 for value in values):
            raise ValueError("Source positions must be positive integers")
        if (self.end_line, self.end_column) < (self.start_line, self.start_column):
            raise ValueError("Source range is reversed")

    def contains(self, line: int, column: int) -> bool:
        return (self.start_line, self.start_column) <= (line, column) < (self.end_line, self.end_column)


def text_digest(text: str) -> str:
    """Editor buffers normalize newlines; byte digests remain producer evidence."""
    return hashlib.sha256(text.replace("\r\n", "\n").replace("\r", "\n").encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class CodeAnchor:
    path: str
    range: SourceRange
    text_sha256: str
    excerpt: str = ""

    def __post_init__(self):
        path = PurePosixPath(self.path)
        if not self.path or path.is_absolute() or ".." in path.parts or "\\" in self.path or ":" in self.path:
            raise ValueError("Code anchors must be workspace-relative paths")
        if len(self.text_sha256) != 64 or any(c not in "0123456789abcdef" for c in self.text_sha256):
            raise ValueError("Code anchors require a text digest")

    @property
    def identity(self) -> str:
        return self.path

    @property
    def display_path(self) -> str:
        return self.path


@dataclass(frozen=True)
class OwnerCodeAnchor:
    owner_ref: ObjectRef
    range: SourceRange
    text_sha256: str
    display_path: str
    excerpt: str = ""

    @property
    def identity(self) -> str:
        return self.owner_ref.key


@dataclass(frozen=True)
class CodeLink:
    object_ref: ObjectRef
    anchor: CodeAnchor | OwnerCodeAnchor
    role: str
    provenance: str
    label: str = ""
    indirect: bool = False

    @property
    def key(self) -> tuple:
        return (self.object_ref.key, self.anchor.identity, self.anchor.range, self.role)


@dataclass(frozen=True)
class NavigationOutcome:
    status: str
    message: str = ""

    @property
    def succeeded(self) -> bool:
        return self.status == "revealed"


@dataclass(frozen=True)
class ObjectCatalog:
    project_id: str
    nodes: tuple[ObjectNode, ...]
    revision: str = ""
    issues: tuple[str, ...] = ()

    def __post_init__(self):
        keys = [node.key for node in self.nodes]
        if len(keys) != len(set(keys)) or any(node.ref.project_id != self.project_id for node in self.nodes):
            raise ValueError("Object catalog has duplicate or foreign identities")

    def to_dict(self) -> dict:
        return {"project_id": self.project_id, "nodes": [node.to_dict() for node in self.nodes],
                "revision": self.revision, "issues": list(self.issues)}

    @classmethod
    def from_dict(cls, value: dict) -> ObjectCatalog:
        if len(value.get("nodes", ())) > 50000:
            raise ValueError("Object catalog exceeds navigation limit")
        return cls(str(value["project_id"]), tuple(ObjectNode.from_dict(v) for v in value["nodes"]),
                   str(value.get("revision", "")), tuple(value.get("issues", ())))
