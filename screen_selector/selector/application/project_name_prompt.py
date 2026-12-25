"""Ask the user for a project name."""

from __future__ import annotations

from PySide6.QtWidgets import QInputDialog, QWidget

from screen_selector.selector.persistence.project_location import project_name_refusal


def ask_project_name(
    parent: QWidget | None, title: str, label: str, offered: str
) -> str | None:
    """Return a name a project can have, exactly as typed; ``None`` when cancelled.

    A refused name comes back for correction with the reason above the field.
    """
    refusal = ""
    while True:
        name, accepted = QInputDialog.getText(
            parent, title, f"{refusal}\n\n{label}" if refusal else label, text=offered
        )
        if not accepted:
            return None
        offered = name.strip()
        refusal = project_name_refusal(offered)
        if not refusal:
            return offered
