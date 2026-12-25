"""Selector supplies its gesture guard; feedback never mutates work selection."""

import weakref

from PySide6.QtCore import QCoreApplication


def install_selector_feedback(window):
    from gui.feedback.composition import install_feedback
    from screen_selector.selector.ui.canvas.interaction.quick_tools import can_switch_tool

    window_ref = weakref.ref(window)

    def can_start():
        current = window_ref()
        return current is not None and can_switch_tool(current.canvas_controller, report=False)

    workspace = install_feedback(window, window.settings_manager, surface_id="selector", can_start=can_start)
    workspace.use_selector(window)
    from .context_feedback.objects import SelectorObjects
    from .context_feedback.provider import SelectorContextProvider
    from ui_common.context_picker.composite import CompositeProvider
    from ui_common.context_picker.objects import object_owners

    providers = []
    if getattr(window, "learning_workspace", None) is not None:
        from learning_workspace.context_feedback.provider import LearningContextProvider
        from learning_workspace.context_feedback.artifacts import LearningArtifactProvider
        from learning_workspace.context_feedback.entities import LearningEntityProvider

        providers.extend((LearningEntityProvider(window), LearningArtifactProvider(window), LearningContextProvider(window)))
    if getattr(window, "cv_panel_widget", None) is not None:
        from screen_selector.cv.context_feedback.provider import CVAuthoringContextProvider
        from screen_selector.cv.context_feedback.runs import CVRunProvider
        from screen_selector.cv.context_feedback.results import CVResultProvider

        providers.extend((CVRunProvider(window), CVResultProvider(window), CVAuthoringContextProvider(window)))
    if getattr(window, "screen_capture_widget", None) is not None:
        from screen_selector.capture.context_feedback.provider import CaptureContextProvider

        providers.append(CaptureContextProvider(window))
    providers.append(SelectorContextProvider(window))
    selector = SelectorObjects(window)
    readers = {"selector": selector, "capture": selector}
    if getattr(window, "cv_panel_widget", None) is not None:
        from screen_selector.cv.context_feedback.objects import CVObjects

        readers["cv"] = CVObjects(window)
    for owner, reader in readers.items():
        object_owners().register(owner, reader)
    window._message_object_readers = readers  # the registry holds them weakly
    workspace.picker.register_provider(window, CompositeProvider(window, providers))
    window._feedback_binding.set_component_translator(
        lambda: workspace.picker.register_component(window.canvas_view, "selector.canvas", QCoreApplication.translate("MainWindow", "Холст")),
    )
    return workspace
