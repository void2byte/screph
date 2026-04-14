"""
gui.search — автономный модуль поиска по настройкам.

Использование:
    from gui.search import SettingsSearchWidget

    widget = SettingsSearchWidget()
    widget.navigate_to_page.connect(my_handler)
"""

from gui.search.widget import SettingsSearchWidget
from gui.search.index import SettingsSearchIndex, SearchResult
from gui.search.data import PAGE_NAMES

__all__ = [
    "SettingsSearchWidget",
    "SettingsSearchIndex",
    "SearchResult",
    "PAGE_NAMES",
]
