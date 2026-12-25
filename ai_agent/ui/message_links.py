"""What the person has put into a message, as links of the transcript: the same in the dialogues of all agents."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from PySide6.QtCore import QCoreApplication, QUrl
from PySide6.QtGui import QDesktopServices

from ai_agent.conversations.service import message_image_path
from ui_common.context_picker.contracts import TargetRef
from ui_common.context_picker.objects import DELETED, OTHER_PROJECT, SAME, object_owners, object_target


def object_name(item: Mapping[str, Any]) -> str:
    """As the object stands in the text of the message."""
    return f"{item['number']}: {item['label']}"


def attached_links(message: Mapping[str, Any]) -> tuple[tuple[str, str], ...]:
    """The objects and the pictures of a message by its ``metadata``, for ``TranscriptMessage.objects``."""
    picture = QCoreApplication.translate("ConnectedAgentChat", "Картинка {number}")
    return (*((object_name(item), f"object:{item['number']}") for item in message.get("objects", ())),
            *((picture.format(number=item["image"]), f"image:{item['image']}") for item in message.get("images", ())))


def open_link(command: str, *, objects: Iterable[Mapping[str, Any]] = (), images: Iterable[Mapping[str, Any]] = (),
              files: Path | None = None) -> str:
    """Show an object in its place or a picture as the person saw it. Gives why there is nothing to show.

    ``files`` is the folder with the pictures of the dialogue. An agent names its own objects by ``address``.
    """
    name, _, what = command.partition(":")
    if name == "image":
        image = next(item for item in images if str(item["image"]) == what)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(message_image_path(files, image))))
        return ""
    try:
        if name == "address":
            target = object_target(what)
        else:
            item = next(item for item in objects if str(item["number"]) == what)
            target = TargetRef.from_dict((item["members"][0] if "members" in item else item)["target"])
        state = object_owners().reveal(target)
    except ValueError:  # an agent has made up the address, or the object cannot be shown now
        state = ""
    if state == DELETED:
        return QCoreApplication.translate("ConnectedAgentChat", "Этого объекта в проекте больше нет.")
    if state == OTHER_PROJECT:
        return QCoreApplication.translate(
            "ConnectedAgentChat", "Объект из другого проекта. Откройте тот проект, чтобы увидеть его.")
    return "" if state == SAME else QCoreApplication.translate(
        "ConnectedAgentChat", "Сейчас показать этот объект нельзя.")


__all__ = ["attached_links", "object_name", "open_link"]
