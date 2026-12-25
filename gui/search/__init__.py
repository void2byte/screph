"""
gui.search — a self-contained settings search module.

Usage:
    from gui.search import SettingsSearchWidget

    widget = SettingsSearchWidget()
    widget.navigate_to_target.connect(my_handler)
"""

from gui.search.widget import SettingsSearchWidget
from gui.search.index import SettingsSearchIndex, SearchResult
from gui.search.data import PAGE_ATTRS, PAGE_NAMES, PAGE_SECTIONS

__all__ = [
    "SettingsSearchWidget",
    "SettingsSearchIndex",
    "SearchResult",
    "PAGE_NAMES",
    "PAGE_ATTRS",
    "PAGE_SECTIONS",
]
