"""Learning-owned registration over its existing dataset/training workspace."""
from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QScrollArea, QSizePolicy, QTabWidget

from application_plugins.workspace_host import install_workspace_host
from application_plugins.workspace_ui import gated_surface, action_binding
from .plugin_ports import build_plugin_services


class _LearningPluginTabs(QTabWidget):
    def changeEvent(self, event):
        if event.type() == QEvent.Type.LanguageChange and self.count():
            self.setTabText(0, QCoreApplication.translate("LearningWorkspaceCoordinator", "Датасеты и обучение"))
        super().changeEvent(event)


def _panel_slot(owner):
    """Contributions share the available body height with the existing workspace."""
    tabs = None

    def add(widget, title):
        nonlocal tabs
        from ui_common.scroll_area import install_scroll_area_content_guard

        if tabs is None:
            tabs = _LearningPluginTabs(owner.learning_page)
            tabs.setObjectName("learningPluginWorkspaceTabs")
            tabs.setTabBarAutoHide(True)
            tabs.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Ignored)
            owner.learning_layout.replaceWidget(owner.learning_splitter, tabs)
            tabs.addTab(owner.learning_splitter,
                        QCoreApplication.translate("LearningWorkspaceCoordinator", "Датасеты и обучение"))
        scroll = QScrollArea(tabs)
        scroll.setObjectName("workspacePluginPanelScroll_" + widget.objectName())
        scroll.setAccessibleName(title)
        scroll.setWidgetResizable(True)
        scroll.setWidget(widget)
        install_scroll_area_content_guard(scroll, widget, preserve_horizontal=True)
        tabs.addTab(scroll, title)

        def remove():
            nonlocal tabs
            tabs.removeTab(tabs.indexOf(scroll))
            scroll.hide()
            scroll.deleteLater()
            if tabs.count() == 1:
                previous = tabs
                tabs.removeTab(0)
                owner.learning_layout.replaceWidget(tabs, owner.learning_splitter)
                owner.learning_splitter.setParent(owner.learning_page)
                owner.learning_splitter.show()
                tabs = None
                previous.hide()
                previous.deleteLater()
        return remove
    return add


def install_learning_plugins(owner, *, contributions=None):
    services = build_plugin_services(owner)
    if owner._settings_manager is not None:
        from gui.settings_plugin_port import build_plugin_services as appearance_services
        services.update(appearance_services(owner._settings_manager))
    surfaces = [gated_surface("learning.datasets", owner.dataset_scroll, splitter=owner.learning_splitter),
                gated_surface("learning.training", owner.training_panel, splitter=owner.learning_splitter)]
    actions = [action_binding("learning.annotate", owner.annotate_dataset_action, agent_invocable=True),
               action_binding("learning.generate", owner.generate_dataset_action, agent_invocable=True)]
    host = install_workspace_host(owner.learning_page, workspace_kind="learning",
                                  settings_manager=owner._settings_manager,
                                  services=services, surfaces=surfaces, actions=actions,
                                  panel_layout=owner.learning_layout, toolbar=owner.workspace_toolbar,
                                  panel_slot=_panel_slot(owner),
                                  port_access={"learning.workspace": "read_write_reviewed_dataset_annotations",
                                               "settings.appearance": "read_only_appearance"},
                                  contributions=contributions)
    owner.workspace_plugin_host = host
    return host


__all__ = ["install_learning_plugins"]
