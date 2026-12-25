"""Policy gates for agent actions."""

from __future__ import annotations

from dataclasses import dataclass

from .contracts import ActionRiskLevel, ActionSpec


@dataclass(frozen=True)
class AgentPolicy:
    denied_actions: frozenset[str] = frozenset()
    codegen_review_enabled: bool = True
    automation_execution_enabled: bool = True
    support_prepare_diagnostics_enabled: bool = True
    cv_mode_plan_mutation_enabled: bool = True
    cv_mode_review_enabled: bool = True
    cv_mode_export_enabled: bool = True
    runtime_dependency_execute_enabled: bool = True
    tree_module_apply_enabled: bool = True
    update_actions_mode: str = "explain_only"
    i18n_actions_mode: str = "open_explain_only"

    def is_action_enabled(self, kind: str) -> bool:
        return kind not in self.denied_actions

    def is_gate_enabled(self, gate: str) -> bool:
        if not gate:
            return True
        gates = {
            "codegen_review": self.codegen_review_enabled,
            "automation_execution": self.automation_execution_enabled,
            "support_prepare_diagnostics": self.support_prepare_diagnostics_enabled,
            "cv_mode_plan_mutation": self.cv_mode_plan_mutation_enabled,
            "cv_mode_review": self.cv_mode_review_enabled,
            "cv_mode_export": self.cv_mode_export_enabled,
            "runtime_dependency_execute": self.runtime_dependency_execute_enabled,
            "tree_module_apply": self.tree_module_apply_enabled,
            "updates_explain_only": self.update_actions_mode == "explain_only",
            "i18n_open_explain_only": self.i18n_actions_mode == "open_explain_only",
        }
        return bool(gates.get(gate, False))


def action_requires_confirmation(spec: ActionSpec) -> bool:
    if spec.permission_required:
        return True
    return spec.risk_level in {
        ActionRiskLevel.MEDIUM,
        ActionRiskLevel.HIGH,
        ActionRiskLevel.DESTRUCTIVE,
    }
