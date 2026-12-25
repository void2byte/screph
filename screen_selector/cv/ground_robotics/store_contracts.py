from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class GroundRoboticsStoredMarkupPackage:
    source_id: str
    markup_refs_ref: str

    def to_dict(self) -> dict[str, str]:
        return {
            "source_id": self.source_id,
            "markup_refs_ref": self.markup_refs_ref,
        }


@dataclass(frozen=True)
class GroundRoboticsStoredRun:
    run_ref: str
    plan_ref: str
    source_bundle_ref: str
    trace_ref: str
    diagnostics_ref: str
    sync_groups_ref: str
    markup_refs_ref: str

    def to_dict(self) -> dict[str, str]:
        return {
            "run_ref": self.run_ref,
            "plan_ref": self.plan_ref,
            "source_bundle_ref": self.source_bundle_ref,
            "trace_ref": self.trace_ref,
            "diagnostics_ref": self.diagnostics_ref,
            "sync_groups_ref": self.sync_groups_ref,
            "markup_refs_ref": self.markup_refs_ref,
        }
