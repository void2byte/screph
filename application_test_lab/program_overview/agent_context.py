"""Present the real context summary in the compact Agent workspace menu."""
from PySide6.QtCore import QPoint
from shiboken6 import isValid

from ..demo_script_runtime import active_hold


def present_agent_context(nav):
    ex = nav.ex
    window = nav._agent_window
    views = window.views
    button, menu = views.details_button, views.details_button.menu()
    yield from ex.presentation.point(button)
    menu.popup(button.mapToGlobal(QPoint(0, button.height())))
    try:
        yield ex.wait(menu.isVisible, "Открыты сведения о контексте агента", 8)
        ex.set_host(menu)
        label = views.context_chips_label
        yield from ex.presentation.point(label, allow_disabled=True)
        yield from active_hold(ex, ex.presentation.timing.region_dwell)
        if ex.parameters.get("screenshots", False):
            ex.screenshot("focus-agent-context")
        return [{"target": label.objectName(), "action": "context_menu_preview"}]
    finally:
        ex.set_host(window)
        if isValid(menu):
            menu.close()
