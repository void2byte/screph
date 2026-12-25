"""industrial optional composition; domain imports stay behind this entrypoint."""
from mode_plugins.api import PluginHandle, PluginSpec
from PySide6.QtCore import QT_TRANSLATE_NOOP
from ._profiles import REGION_CAPABILITIES, workflow_profile


def agent_provider():
    from screen_selector.cv.industrial.agent_provider import IndustrialCvAgentProvider
    return IndustrialCvAgentProvider()


def install(host):
    from mode_plugins.owner_adapter import install_workspace
    from screen_selector.cv.panel.industrial_workspace import (
        install_industrial_cv_workspace, refresh_industrial_cv_workspace,
    )
    workspace = install_workspace(
        host, install_industrial_cv_workspace, refresh_industrial_cv_workspace,
        "industrial_cv_workspace", "industrial.workspace",
    )
    from PySide6.QtCore import QObject, QCoreApplication, QEvent
    from PySide6.QtGui import QAction

    actions = []
    for name, label, choose in (
        ("industrialProgramOpen", QT_TRANSLATE_NOOP("MenuBuilder", "Промышленная программа…"), False),
        ("industrialProgramChoose", QT_TRANSLATE_NOOP("MenuBuilder", "Выбрать промышленный пакет…"), True),
    ):
        action = QAction(host.parent)
        action.setObjectName(name)
        action.triggered.connect(
            lambda _checked=False, select=choose: host.service("industrial.program").open(choose=select)
        )
        host.add_action(action, slot="shell.file")
        actions.append((action, label))

    def refresh_actions():
        try:
            host.service("industrial.program").require_active()
            available = True
        except RuntimeError:
            available = False
        for action, label in actions:
            action.setText(QCoreApplication.translate("MenuBuilder", label))
            action.setVisible(available)

    class Translator(QObject):
        def eventFilter(self, watched, event):
            if event.type() == QEvent.Type.LanguageChange:
                refresh_actions()
            return False

    translator = Translator(host.parent)
    host.parent.installEventFilter(translator)

    def refresh():
        workspace.refresh()
        refresh_actions()

    def shutdown():
        workspace.shutdown()
        host.parent.removeEventFilter(translator)
        translator.deleteLater()

    handle = PluginHandle(refresh=refresh, transition_blocker=workspace.transition_blocker, shutdown=shutdown)
    host.own_lifecycle(handle)
    refresh_actions()
    from mode_plugins.platform_ui import with_platform_controls
    return with_platform_controls(host, handle, "industrial")



def plugin():
    from ._platforms import ROS2, CV
    from screen_selector.cv.industrial.workflow_status import industrial_workflow_status
    profile = workflow_profile(industrial_workflow_status())
    return PluginSpec(
        id="screph.industrial", mode="industrial", experimental=True,
        title=QT_TRANSLATE_NOOP("ProgramModePresentation", "Промышленное зрение"),
        translation_context="ProgramModePresentation",
        selectable=True,
        unavailable_reason='',
        surface_id="industrial.workspace",
        cv_profile=profile,
        selector_profile={**profile,
            "capabilities": REGION_CAPABILITIES,
            "allowed_feature_kinds": ("region",),
            "note": 'Industrial mode applies and edits canonical region features for defect and measurement-zone markup.',
        },
        agent_provider=agent_provider, install=install,
        platforms=(ROS2, CV), default_platform="ros2",
    )
