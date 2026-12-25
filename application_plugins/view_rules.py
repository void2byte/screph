"""What a view adjustment may never do, and why. The rules are code: no record can relax them."""

from __future__ import annotations

import re

from PySide6.QtCore import QRegularExpression
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (QAbstractButton, QDockWidget, QMainWindow, QMenu, QMenuBar, QStatusBar,
                               QToolBar, QWidget)

from .window_kinds import CLOSED_KINDS

# Codes; the interface explains them in view_texts.
CLOSED_WINDOW, PROTECTED, MANAGED = "closed_window", "protected", "managed"
WARNING_NAME, HOLDS_PROTECTED, WINDOW_PART = "warning_name", "holds_protected", "window_part"
NO_CAPTION = "no_caption"


def _words(words: str) -> str:
    """The words inside a name, written as ``codegen_stop_btn`` or as ``timelineStop``."""
    lower = words.split()
    return (rf"(?:(?<![A-Za-z])(?:{'|'.join(lower)})|(?:{'|'.join(word.capitalize() for word in lower)}))"
            r"(?![a-z])")


# A person has to find these in every version of the interface. The same expression is given to
# Qt, which looks through a whole panel without creating a Python object for every control.
_PROTECTED = (r"^(?:SelectorOpen\w*|SelectorBrowseProjects|codegen_open_file_btn|program_mode_header_combo"
              r"|programMode\w*|applicationPluginsAction|codegenPluginManager|externalAgentMcpIndicator"
              rf"|.*{_words('save stop abort record recording support feedback')}.*)$")
_PROTECTED_NAME = re.compile(_PROTECTED, re.ASCII)
# The owner shows, hides or rewrites these from its own state and would undo an adjustment.
_MANAGED_NAME = re.compile(
    r"timelineMarkupCrop|recordingCodegenButton|canvasDismissCommandIssue|selectorSimplifiedWorkflow"
    r"|timelineAccessory\w+|timelineShowAllFrames|timelineFrameScope\w+|timelineHiddenPlayhead"
    r"|timelineScopeGroup|timelineThumbnailMarkup|timelineSpeedCustom|timelinePlayback(?:Options|Group)"
    r"|timeline(?:First|Play|Last)|ToolsPanelAdvancedToggle|ToolsPanelActiveTool|ToolsPanelShapeButton_\w+"
    r"|pluginSurface_\w+|workspacePlugin\w+", re.ASCII)
# The caption of such a command is a warning. A softer one would mislead.
_WARNING_NAME = re.compile(_words(
    "delete remove clear reset discard erase trash overwrite replace disconnect revoke restore undo run "
    "restart debug start launch execute send submit publish upload share apply confirm approve accept reject "
    "allow deny cancel install uninstall close exit quit compute calculate"), re.ASCII)


def refusal(record: dict) -> str:
    """Refuse by the names alone, so the list explains a record even while its window is closed."""
    name, operation = record["path"].rpartition("/")[2], record["operation"]
    if record["window"] in CLOSED_KINDS:
        return CLOSED_WINDOW
    if _MANAGED_NAME.fullmatch(name):
        return MANAGED
    # A wider command is only easier to find.
    if operation != "min_width" and _PROTECTED_NAME.fullmatch(name):
        return PROTECTED
    if operation == "rename" and _WARNING_NAME.search(name):
        return WARNING_NAME
    return ""


def _holds_protected(widget: QWidget) -> bool:
    names = QRegularExpression(_PROTECTED)
    return bool(
        widget.findChildren(QWidget, names) or widget.findChildren(QAction, names)
        or any(_PROTECTED_NAME.fullmatch(action.objectName()) for action in widget.actions())
        or any(button.property("riskAction") for button in widget.findChildren(QAbstractButton)))


def widget_refusal(window: QWidget, widget: QWidget, operation: str) -> str:
    """Refuse by what the control is. ``widget`` is the page for a tab and the menu for a menu."""
    if (isinstance(widget, (QDockWidget, QMainWindow, QMenuBar, QStatusBar, QToolBar))
            or widget.isWindow() and not isinstance(widget, QMenu)
            or isinstance(window, QMainWindow) and window.centralWidget() is widget):
        # Qt saves the state of docks and tool bars, so a change would outlive the adjustment.
        return WINDOW_PART
    if widget.property("riskAction") and operation != "min_width":
        return WARNING_NAME if operation == "rename" else PROTECTED
    if operation == "hide" and _holds_protected(widget):
        return HOLDS_PROTECTED
    return ""
