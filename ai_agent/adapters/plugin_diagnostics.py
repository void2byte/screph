"""Read-only projection of the existing process plugin diagnostics owner."""
from PySide6.QtCore import QCoreApplication

from ai_agent.contracts import ActionResult, ActionSpec, ActionStatus


def plugin_diagnostics_specs():
    return (ActionSpec(
        kind="plugins.runtime_diagnostics", competence="application", adapter_key="plugin_diagnostics",
        title=QCoreApplication.translate("PluginDiagnosticsAgentAdapter", "Диагностика работающих плагинов"),
        summary="Read bounded, detached failure metadata of live plugin hosts in this process. "
                "Finite codes only; no exception messages, paths, credentials or owner handles. "
                "Drained hosts disappear. This is not discovery, complete health or lifecycle authority.",
        input_schema={"type": "object", "additionalProperties": False, "properties": {}},
    ),)


class PluginDiagnosticsAgentAdapter:
    key = "plugin_diagnostics"
    competence = "application"

    def action_is_available(self, spec):
        return spec.kind == "plugins.runtime_diagnostics"

    def preview(self, request, spec):
        return self._read(spec, preview=True)

    def apply(self, request, spec):
        return self._read(spec, preview=False)

    def _read(self, spec, *, preview):
        if not self.action_is_available(spec):
            return ActionResult.unsupported_action(kind=spec.kind, competence=spec.competence, adapter_key=self.key)
        from application_plugins.api import runtime_diagnostics
        try:
            rows = runtime_diagnostics()
        except RuntimeError:
            return ActionResult.blocked(kind=spec.kind, competence=spec.competence,
                code="agent.plugins.diagnostics_unavailable",
                message=QCoreApplication.translate("PluginDiagnosticsAgentAdapter", "Диагностика плагинов сейчас недоступна."))
        value = {"records": rows, "count": len(rows), "limit": 1024,
                 "scope": "live_hosts_current_process", "complete_health_report": False}
        return ActionResult(status=ActionStatus.PREVIEW if preview else ActionStatus.APPLIED,
            kind=spec.kind, competence=spec.competence,
            preview_payload=value if preview else {}, output_payload={} if preview else value)
