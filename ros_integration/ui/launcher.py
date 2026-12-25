"""Lazy composition boundary used by the main settings window."""

from shiboken6 import isValid
from screph_process.messages import translate


def open_project_dialog(main_window, *, parent):
    """Explicit Canvas settings, safely parented above a modal Save dialog."""
    from PySide6.QtCore import Qt
    from ros_integration.project_draft import project_owner_identity
    from ros_integration.service import RosIntegrationService
    from .dialog import RosIntegrationDialog

    owner = main_window.canvas_controller
    identity = project_owner_identity(owner)
    dialog = getattr(owner, "_ros_project_settings_dialog", None)
    if dialog is not None and isValid(dialog):
        if not dialog._closing and dialog._project_owner_identity == identity and dialog.parent() is parent:
            dialog.show(); dialog.raise_(); dialog.activateWindow()
            return dialog
        dialog.cleanup()
        if not dialog.cleanup_complete:
            raise ValueError(translate(
                "RosMessages",
                "Предыдущее окно ROS завершает работу. Повторите открытие после остановки.",
            ))
        dialog.deleteLater()
    settings = main_window.settings_manager
    dialog = RosIntegrationDialog(parent, settings_manager=settings, service=RosIntegrationService(settings),
                                  project_owner=owner)
    owner._ros_project_settings_dialog = dialog
    dialog.setWindowModality(Qt.WindowModality.WindowModal)

    def parent_finished(*_args):
        # The Save dialog may be destroyed immediately after exec returns.
        # Move the ROS owner to the durable Selector before asynchronous drain.
        if isValid(dialog):
            dialog.setParent(main_window, Qt.WindowType.Dialog)
            dialog.cleanup()
    parent.finished.connect(parent_finished)
    dialog.show(); dialog.raise_(); dialog.activateWindow()
    return dialog


def open_dialog(main_window):
    dialog = getattr(main_window, "_ros_integration_dialog", None)
    if dialog is not None and isValid(dialog):
        if not dialog.cleanup_complete and dialog._closing:
            dialog.show()
            dialog.raise_()
            dialog.activateWindow()
            return dialog
        if not dialog._closing:
            dialog.show()
            dialog.raise_()
            dialog.activateWindow()
            return dialog
        dialog.deleteLater()
    from ros_integration.service import RosIntegrationService
    from ros_integration.adapters.capture import deliver_frame
    from .dialog import RosIntegrationDialog

    settings = main_window.settings_manager
    dialog = RosIntegrationDialog(
        main_window, settings_manager=settings, service=RosIntegrationService(settings),
        deliver_frame=lambda frame: deliver_frame(main_window, frame),
    )
    main_window._ros_integration_dialog = dialog
    dialog.show()
    dialog.raise_()
    dialog.activateWindow()
    return dialog


def shutdown(main_window):
    page = getattr(main_window, "ros_settings_tab", None)
    if page is not None and isValid(page):
        page.cleanup()
    dialog = getattr(main_window, "_ros_integration_dialog", None)
    if dialog is not None and isValid(dialog):
        dialog.cleanup()
