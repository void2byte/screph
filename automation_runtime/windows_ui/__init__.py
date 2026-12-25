"""Optional, read-only Windows UI discovery for generated programs.

Importing this module neither starts a helper nor depends on Qt/Selector.
Input remains owned by the user's selected Screph input backend.
"""
from .client import WindowsUiClient
from .contracts import FindResult, UiLocator, UiMatch, UiSelector
from .tree_contracts import UiTreeNode, UiTreeResult, UiWindowInfo

__all__ = ["WindowsUiClient", "FindResult", "UiLocator", "UiMatch", "UiSelector",
           "UiTreeNode", "UiTreeResult", "UiWindowInfo"]
