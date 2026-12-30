"""What the person has put into a message, as links of the transcript: the same in the dialogues of all agents."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from typing import Any

from PySide6.QtCore import QCoreApplication, QUrl
from PySide6.QtGui import QCursor, QDesktopServices
from PySide6.QtWidgets import QMenu, QWidget

from ai_agent.conversations.service import message_image_path
from ui_common.context_picker.contracts import TargetRef
from ui_common.context_picker.objects import DELETED, OTHER_PROJECT, SAME, object_owners, object_target


def object_name(item: Mapping[str, Any]) -> str:
    """As the object stands in the text of the message."""
    return f"{item['number']}: {item['label']}"


def address_name(address: str) -> str:
    """Of the object as it is now; "" when it cannot be read or the agent has made the address up."""
    try:
        ((_state, facts),) = object_owners().read([object_target(address)])
    except ValueError:
        return ""
    return facts.label if facts is not None else ""


def attached_links(message: Mapping[str, Any]) -> tuple[tuple[str, str], ...]:
    """The objects and the pictures of a message by its ``metadata``, for ``TranscriptMessage.objects``."""
    picture = QCoreApplication.translate("ConnectedAgentChat", "Картинка {number}")
    return (*((object_name(item), f"object:{item['number']}") for item in message.get("objects", ())),
            *((picture.format(number=item["image"]), f"image:{item['image']}") for item in message.get("images", ())))


def open_link(command: str, *, parent: QWidget, report: Callable[[str], None],
              objects: Iterable[Mapping[str, Any]], images: Iterable[Mapping[str, Any]] = (),
              files: Path | None = None) -> None:
    """Resolve a saved link at click time. A set is a choice, not its first member."""
    name, _, what = command.partition(":")
    if name == "image":
        image = next((item for item in images if str(item["image"]) == what), None)
        path = message_image_path(files, image) if image else None
        if not path or not path.is_file() or not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
            report(QCoreApplication.translate("ConnectedAgentChat", "Не удалось открыть картинку из сообщения."))
        return
    item = None
    if name == "object":
        item = next((item for item in objects if str(item["number"]) == what), None)
        if item and (members := item.get("members")):
            menu = QMenu(parent)
            for index, member in enumerate(members):
                if len(members) <= 25:
                    section = menu
                elif not index % 25:
                    section = menu.addMenu(f"{index + 1}–{min(index + 25, len(members))}")
                title = " ".join(member["label"].split()).replace("&", "&&")
                action = section.addAction(f"{index + 1}. {title}")
                action.triggered.connect(lambda _checked=False, row=member: _show(report, row))
            menu.aboutToHide.connect(menu.deleteLater)
            menu.popup(QCursor.pos())
            return
    _show(report, item, address=what if name == "address" else "")


def _show(report, item, *, address=""):
    try:
        target = TargetRef.from_dict(item["target"]) if item and "target" in item else object_target(address)
        state = object_owners().reveal(target)
    except ValueError:  # an agent has made up the address, or the object cannot be shown now
        state = ""
    if state == DELETED:
        report(QCoreApplication.translate("ConnectedAgentChat", "Этого объекта в проекте больше нет."))
    elif state == OTHER_PROJECT:
        report(QCoreApplication.translate(
            "ConnectedAgentChat", "Объект из другого проекта. Откройте тот проект, чтобы увидеть его."))
    elif state != SAME:
        report(QCoreApplication.translate("ConnectedAgentChat", "Сейчас показать этот объект нельзя."))


__all__ = ["attached_links", "object_name", "open_link"]
