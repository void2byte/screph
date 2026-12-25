from PySide6.QtGui import QAction
from PySide6.QtWidgets import QLabel
from application_plugins.api import PluginContribution
from .common import PLUGIN_ID, ProbePanel, ROOT, reject


def install(host):
    panel = ProbePanel(host, "code")
    host.add_widget(panel, slot="code.panel")
    sidebar = QLabel("Conformance sidebar", host.parent)
    sidebar.setObjectName("conformanceCodeSidebar")
    host.add_widget(sidebar, slot="code.sidebar")
    action = QAction("Conformance: increment", host.parent)
    action.setObjectName("conformanceCodeMenuIncrement")
    action.triggered.connect(lambda: panel.invoke("MenuIncrement", panel.increment))
    host.add_action(action, slot="code.menu")
    offered = "code.workspace" in host.describe()["services"]

    def port():
        service = host.service("code.workspace")
        snapshot = panel.require_code(service)
        return service, snapshot

    def snapshot():
        service, state = port()
        return state

    def open_file():
        service, state = port()
        return service.open_file("probe.txt", expected_generation=state["generation"])

    def stage():
        service, state = port()
        return service.stage_task("Conformance: inspect the disposable probe; do not run or submit anything.",
                                  expected_generation=state["generation"])

    def bad_path():
        service, _state = port()
        return reject(lambda: service.open_file("../outside.txt"))

    def bad_generation():
        service, state = port()
        return reject(lambda: service.stage_task("must not appear", expected_generation=state["generation"] + 1))

    def invalid_task():
        service, _state = port()
        return reject(lambda: service.stage_task(""))

    for name, callback in (("Snapshot", snapshot), ("OpenFile", open_file), ("StageTask", stage),
                           ("OutsidePath", bad_path), ("BadGeneration", bad_generation), ("InvalidTask", invalid_task)):
        panel.action(name, callback, available=offered,
                     page="Negative" if name in {"OutsidePath", "BadGeneration", "InvalidTask"} else "Data")
    return panel.handle


def plugin():
    # These are owner-published Code surfaces. Main settings/account have no
    # corresponding slot or surface and are never inspected by this plugin.
    return PluginContribution(PLUGIN_ID, "Проверка: Code", install,
                              hidden_surfaces=frozenset({"code.objects", "code.materials"}))
