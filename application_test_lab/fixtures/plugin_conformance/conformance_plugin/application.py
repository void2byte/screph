from PySide6.QtGui import QAction
from application_plugins.api import PluginContribution
from .common import PLUGIN_ID, ProbePanel


def install(host):
    panel = ProbePanel(host, "application")
    description = host.describe()
    host.add_widget(panel, slot="application.workspace")
    action = QAction("Conformance: increment", host.parent)
    action.setObjectName("conformanceApplicationMenuIncrement")
    action.triggered.connect(lambda: panel.invoke("MenuIncrement", panel.increment))
    host.add_action(action, slot="application.menu")
    panel.record("Services", "ok", {"offered": description["services"]})
    return panel.handle


def plugin():
    return PluginContribution(PLUGIN_ID, "Проверка: окно расширений", install)
