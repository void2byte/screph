from __future__ import annotations

from dataclasses import dataclass

from .domain.diagnostics import IndustrialDiagnostic


class IndustrialCvPersistenceError(RuntimeError):
    def __init__(self, diagnostic: IndustrialDiagnostic) -> None:
        self.diagnostic = diagnostic
        super().__init__(f"{diagnostic.code}: {diagnostic.message}")


@dataclass(frozen=True)
class IndustrialCvStoredRun:
    run_ref: str
    plan_ref: str
    trace_ref: str
    report_ref: str
    diagnostics_ref: str
    markup_refs_ref: str = ""

    def to_dict(self) -> dict[str, str]:
        return {
            "run_ref": self.run_ref,
            "plan_ref": self.plan_ref,
            "trace_ref": self.trace_ref,
            "report_ref": self.report_ref,
            "diagnostics_ref": self.diagnostics_ref,
            "markup_refs_ref": self.markup_refs_ref,
        }
