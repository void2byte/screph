from PySide6.QtGui import QAction
from PySide6.QtWidgets import QLabel
from application_plugins.api import PluginContribution
from .common import PLUGIN_ID, ProbePanel


def install(host):
    description = host.describe()
    kind = description["workspace_kind"]
    if any(word in kind.lower() for word in ("settings", "account", "auth")):
        raise ValueError("conformance_protected_workspace")
    panel = ProbePanel(host, kind)
    if "workspace.panel" in description["widget_slots"]:
        host.add_widget(panel, slot="workspace.panel")
    else:
        panel.record("Panel", "unavailable", {"reason": "workspace_panel_slot_absent"})
    if "workspace.toolbar" in description["widget_slots"]:
        label = QLabel("Conformance", host.parent)
        label.setObjectName(panel.prefix + "ToolbarLabel")
        host.add_widget(label, slot="workspace.toolbar")
    for slot in description["action_slots"]:
        action = QAction("Conformance: increment", host.parent)
        action.setObjectName(panel.prefix + ("ToolbarIncrement" if slot == "workspace.toolbar" else "MenuIncrement"))
        action.triggered.connect(lambda: panel.invoke("MenuIncrement", panel.increment))
        host.add_action(action, slot=slot)
    panel.record("Host", "ok", description)
    return panel.handle


def plugin():
    return PluginContribution(PLUGIN_ID, "Проверка публичных интерфейсов", install)
