"""Plugin lease boundary over the shared, session-scoped Workbench owner port."""
from .owner_port import RunInspectionPort


class RuntimeWorkspacePort(RunInspectionPort):
    def __init__(self, owner, *, require_active):
        super().__init__(owner)
        self._require_active = require_active

    def _require_scope(self):
        self._require_active()

    def describe(self):
        result = super().describe()
        result["scope"] = "active_plugin_runtime_session"
        return result


def build_plugin_services(owner):
    return {"runtime.workspace": lambda require_active: RuntimeWorkspacePort(owner, require_active=require_active)}


__all__ = ["RuntimeWorkspacePort"]
