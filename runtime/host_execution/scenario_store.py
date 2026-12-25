"""Application-owned interrupted work. Store data only, never an executable command or an input grant."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import json

from runtime.portable_values import freeze_portable_mapping, portable_to_document
from runtime.program.clients import SourceWorkspace

from .protocol import Refused, digest, hex_string, require
from .window_identity import create_document

_SCHEMA = "screph.scenario.1"
_ACTIVE = "screph.scenario.active.1"
_LIMIT = 256 * 1024


def _path(workspace, run_id):
    require(isinstance(workspace, SourceWorkspace) and hex_string(run_id, 32), "resume.invalid_storage")
    path = workspace.home.absolute() / "interrupted-scenarios" / (run_id + ".json")
    require(path.resolve() == path, "resume.invalid_storage")
    return path


@dataclass(frozen=True, slots=True, repr=False)
class ScenarioDefinition:
    """An application supplies a closed set of typed fields. Only references belong in public progress."""

    workspace: SourceWorkspace
    fields: Mapping

    def __post_init__(self):
        require(isinstance(self.workspace, SourceWorkspace) and self.fields, "resume.invalid_definition")
        try:
            object.__setattr__(self, "fields", freeze_portable_mapping(self.fields, "scenario"))
        except (ValueError, TypeError):
            raise Refused("resume.invalid_definition") from None

    @property
    def reference(self):
        return digest(portable_to_document(self.fields))

    @staticmethod
    def _active_path(workspace):
        require(isinstance(workspace, SourceWorkspace), "resume.invalid_storage")
        path = workspace.home.absolute() / "active-scenario.json"
        require(path.resolve() == path, "resume.invalid_storage")
        return path

    def _start(self, run_id, contract, ancestors):
        require(hex_string(run_id, 32) and hex_string(contract)
                and all(hex_string(r, 32) for r in ancestors), "resume.invalid_binding")
        return dict(schema=_ACTIVE, run_id=run_id, contract=contract, ancestors=list(ancestors),
                    fields=portable_to_document(self.fields))

    def start_reference(self, run_id, contract, ancestors):
        return digest(self._start(run_id, contract, ancestors))

    def begin(self, run_id, contract, ancestors):
        """One private draft per exclusively reserved client. Never replace a crashed writer's assignment."""
        path = self._active_path(self.workspace)
        data = self._start(run_id, contract, ancestors)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            require(len(json.dumps(data, indent=2, allow_nan=False).encode("ascii")) <= _LIMIT,
                    "resume.definition_too_large")
            create_document(path, data)
            self.active(self.workspace, run_id, contract=contract)
            return digest(data)
        except Refused as exc:
            if exc.code == "window.approval_used":
                raise Refused("resume.start_review_required") from None
            raise
        except (OSError, ValueError, RecursionError):
            raise Refused("resume.definition_write_failed") from None

    @classmethod
    def _pending(cls, workspace):
        path = cls._active_path(workspace)
        try:
            if not path.exists():
                return None
            require(path.is_file(), "resume.invalid_storage")
            with path.open("rb") as stream:
                raw = stream.read(_LIMIT + 1)
            require(len(raw) <= _LIMIT, "resume.definition_too_large")
            data = json.loads(raw)
            require(set(data) == {"schema", "run_id", "contract", "ancestors", "fields"}
                    and data["schema"] == _ACTIVE and hex_string(data["run_id"], 32)
                    and hex_string(data["contract"])
                    and isinstance(data["ancestors"], list) and all(hex_string(r, 32) for r in data["ancestors"]),
                    "resume.start_changed")
            return data
        except (OSError, KeyError, TypeError, ValueError, RecursionError):
            raise Refused("resume.start_changed") from None

    @classmethod
    def pending(cls, workspace):
        """Report the single unfinished first launch by ID only. Do not search other run folders."""
        data = cls._pending(workspace)
        return data["run_id"] if data else None

    @classmethod
    def active(cls, workspace, run_id, *, contract=None):
        """Only data from the private client directory can rebuild a first attempt."""
        data = cls._pending(workspace)
        require(data is not None, "resume.start_missing")
        require(data["run_id"] == run_id and (contract is None or data["contract"] == contract),
                "resume.start_changed")
        return cls(workspace, data["fields"]), tuple(data["ancestors"]), digest(data)

    def retire(self, run_id, reference):
        """Drop only the matching transient parameters. Admission records and receipts stay append-only."""
        _, _, current = self.active(self.workspace, run_id)
        require(current == reference, "resume.start_changed")
        try:
            self._active_path(self.workspace).unlink()
        except OSError:
            raise Refused("resume.draft_cleanup_required") from None

    @classmethod
    def for_session(cls, workspace, restored, interrupted):
        """Read only the definition linked by the restored session, never the latest file on disk."""
        require(restored is not None and restored.ancestors, "resume.wrong_session")
        origin = restored.interruption
        require(origin and origin.get("previous_run") == interrupted, "resume.wrong_session")
        return cls.load(workspace, interrupted, checkpoint=origin.get("checkpoint_ref"),
                        reference=origin.get("definition_ref"))

    def _record(self, run_id, checkpoint):
        return dict(schema=_SCHEMA, run_id=run_id, checkpoint=checkpoint, fields=portable_to_document(self.fields))

    def ensure(self, run_id, checkpoint):
        """A missing response may leave the exact durable work in place. Never overwrite another definition."""
        if not _path(self.workspace, run_id).exists():
            return self.save(run_id, checkpoint)
        reference = digest(self._record(run_id, checkpoint))
        self.load(self.workspace, run_id, checkpoint=checkpoint, reference=reference)
        return reference

    def save(self, run_id, checkpoint):
        """Publish the reference to the caller only after the closed run's work is durable."""
        require(hex_string(checkpoint), "resume.unverified")
        try:
            path = _path(self.workspace, run_id)
            path.parent.mkdir(parents=True, exist_ok=True)
            record = self._record(run_id, checkpoint)
            require(len(json.dumps(record, indent=2, allow_nan=False).encode("ascii")) <= _LIMIT,
                    "resume.definition_too_large")
            create_document(path, record)
            reference = digest(record)
            self.load(self.workspace, run_id, checkpoint=checkpoint, reference=reference)
            return reference
        except (OSError, ValueError, RecursionError):
            raise Refused("resume.definition_write_failed") from None
        except Refused as exc:
            if exc.code == "window.approval_used":
                raise Refused("resume.definition_exists") from None
            raise

    @classmethod
    def load(cls, workspace, run_id, *, checkpoint, reference):
        """Never reconstruct work from the diagnostic summary or let a report supply a path."""
        require(hex_string(checkpoint) and hex_string(reference), "resume.unverified")
        try:
            path = _path(workspace, run_id)
            require(path.is_file(), "resume.definition_missing")
            with path.open("rb") as stream:
                raw = stream.read(_LIMIT + 1)
            require(len(raw) <= _LIMIT, "resume.definition_too_large")
            value = json.loads(raw)
            require(digest(value) == reference, "resume.definition_changed")
            definition = cls(workspace, value["fields"])
            require(value == definition._record(run_id, checkpoint), "resume.definition_changed")
            return definition
        except (OSError, TypeError, KeyError, ValueError, RecursionError):
            raise Refused("resume.definition_changed") from None
