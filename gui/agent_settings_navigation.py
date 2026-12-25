"""Finite navigation exported by the actual settings window composition."""
from PySide6.QtCore import Qt


def registered_pages(window):
    specs = getattr(window, "_page_specs", ())
    if not specs:
        return []
    pages = []
    nav = getattr(window, "nav_list", None)
    selected = nav.currentRow() if nav is not None else -1
    for row, (item, index) in enumerate(getattr(window, "_nav_items", ())):
        if index is None or not 0 <= index < len(specs):
            continue
        attr = specs[index]["attr"]
        section = item.data(Qt.ItemDataRole.UserRole)
        page_id = attr + (":support" if section == "support" else "")
        pages.append({"page_id": page_id, "title": item.text(), "page_index": index,
                      "nav_row": row, "selected": row == selected,
                      "loaded": getattr(window, attr, None) is not None})
    return pages


def open_registered_page(window, page_id):
    page = next((page for page in registered_pages(window) if page["page_id"] == page_id), None)
    if page is None:
        raise ValueError("settings.page_unavailable")
    window.nav_list.setCurrentRow(page["nav_row"])
    # Clicking an already active Account item still chooses its section.
    item = window.nav_list.item(page["nav_row"])
    if page_id.startswith("account_page"):
        window._open_account_nav_section(item)
    else:
        window._select_page_index(page["page_index"])
    window.show()
    window.raise_()
    window.activateWindow()
