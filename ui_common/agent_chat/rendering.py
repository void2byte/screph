"""Qt-native Markdown and message formatting; never executes message HTML."""
from __future__ import annotations

from dataclasses import dataclass
from html import escape
import re
from typing import Callable, Hashable
from urllib.parse import quote, urlsplit

from PySide6.QtCore import QCoreApplication
from PySide6.QtGui import QPalette, QTextCharFormat, QTextCursor, QTextDocument

from ui_common.palette import html_palette_tokens

from .places import place_url

COPY_ICON_URL = "screph-chat-icon:copy"


@dataclass(frozen=True)
class TranscriptMessage:
    id: str
    role: str
    label: str
    content: str
    details: str = ""
    collapsed: bool = False
    markdown: bool = True
    activity: tuple[TranscriptMessage, ...] = ()
    # Label and name of what the owner of the view carries out: objects under the text, actions beside Copy.
    objects: tuple[tuple[str, str], ...] = ()
    actions: tuple[tuple[str, str], ...] = ()
    # What the owner of ``TranscriptPlaces`` shows under the text as a live widget.
    place: Hashable = None


def safe_web_link(href: str) -> bool:
    try:
        url = urlsplit(href)
        return url.scheme.lower() in {"http", "https"} and bool(url.hostname) and not url.username
    except ValueError:
        return False


def markdown_html(content: str, allowed_link: Callable[[str], bool] | None = None) -> str:
    """Parse with Qt, drop image resources, and retain only approved link targets."""
    document = QTextDocument()
    document.setMarkdown(content, QTextDocument.MarkdownFeature.MarkdownDialectGitHub
                         | QTextDocument.MarkdownFeature.MarkdownNoHTML)
    policy = allowed_link or safe_web_link
    fragments = []
    block = document.begin()
    while block.isValid():
        iterator = block.begin()
        while not iterator.atEnd():
            fragment = iterator.fragment()
            if fragment.isValid():
                fragments.append((fragment.position(), fragment.length(), fragment.charFormat()))
            iterator += 1
        block = block.next()
    for position, length, fmt in reversed(fragments):
        cursor = QTextCursor(document)
        cursor.setPosition(position)
        cursor.setPosition(position + length, QTextCursor.MoveMode.KeepAnchor)
        if fmt.isImageFormat():
            # Remote images and local file reads need the owning attachment flow.
            cursor.insertText(QCoreApplication.translate("AgentChat", "[изображение]"), QTextCharFormat())
        elif fmt.isAnchor() and not policy(fmt.anchorHref()):
            fmt.setAnchor(False)
            fmt.setAnchorHref("")
            cursor.setCharFormat(fmt)
    html = document.toHtml()
    body = re.search(r"<body[^>]*>(.*)</body>", html, flags=re.DOTALL)
    return body.group(1) if body else escape(content).replace("\n", "<br>")


def render_message_html(message: TranscriptMessage, palette: QPalette, *, expanded: bool = False,
                        allowed_link: Callable[[str], bool] | None = None,
                        activity_expanded: bool = False,
                        expanded_ids: frozenset[str] = frozenset(), icon_size: int = 16) -> str:
    colors = html_palette_tokens(palette)
    identifier = quote(message.id, safe="")
    user = message.role.lower() == "user"
    error = message.role.lower() == "error"
    title_color = colors["text"] if user or error else colors["muted"]
    heading = escape(message.label, quote=False)
    copy = QCoreApplication.translate("AgentChat", "Копировать")
    details = (QCoreApplication.translate("AgentChat", "Свернуть") if expanded
               else QCoreApplication.translate("AgentChat", "Подробнее"))
    action = (f"<a href='screph-chat:copy/{identifier}' title='{escape(copy, quote=True)}'>"
              f"<img src='{COPY_ICON_URL}' width='{icon_size}' height='{icon_size}' "
              f"alt='{escape(copy, quote=True)}' /></a>")
    toggle = (f"<a href='screph-chat:toggle/{identifier}' style='color:{colors['muted']};'>{details}</a>")
    controls = toggle if message.collapsed else ""
    if message.details and not message.collapsed:
        controls = toggle
    align = "right" if user else "left"

    def commands(rows):
        return "".join(f"<a href='screph-chat:do/{identifier}/{quote(name, safe='')}' "
                       f"style='color:{colors['link']};'>{escape(label)}</a> &nbsp; " for label, name in rows)

    header = (f"<p align='{align}' style='margin-top:18px;margin-bottom:6px;"
              f"color:{title_color};font-size:small;'><b>{heading}</b> &nbsp; {controls}</p>")
    if message.activity:
        activity_label = (
            QCoreApplication.translate("AgentChat", "Скрыть историю действий ({count})") if activity_expanded
            else QCoreApplication.translate("AgentChat", "Показать историю действий ({count})")
        ).format(count=len(message.activity))
        history = (f"<p><a href='screph-chat:activity/{identifier}' "
                   f"style='color:{colors['muted']};'>{escape(activity_label)}</a></p>")
        if activity_expanded:
            history += "".join(render_message_html(
                item, palette, expanded=item.id in expanded_ids, allowed_link=allowed_link,
                icon_size=icon_size,
            ) for item in message.activity)
        header = history + header
    if message.collapsed and not expanded:
        summary = message.content.strip().splitlines()[0][:130] if message.content.strip() else ""
        return header + f"<p style='margin-top:0;color:{colors['muted']};'>{escape(summary)}</p>"
    body = (markdown_html(message.content, allowed_link) if message.markdown and not user
            else "<p style='white-space:pre-wrap;'>" + escape(message.content).replace("\n", "<br>") + "</p>")
    if user and not message.content.strip():
        body = ""  # only objects or pictures
    elif user:
        body = (f"<table width='100%' cellspacing='0' cellpadding='10'><tr>"
                f"<td width='16%'></td><td width='84%' bgcolor='{colors['chip']}'>{body}</td></tr></table>")
    if expanded and message.details:
        body += (f"<p style='color:{colors['muted']};white-space:pre-wrap;font-size:small;'>"
                 + escape(message.details).replace("\n", "<br>") + "</p>")
    if message.place is not None:
        body += (f"<p align='{align}' style='margin-top:8px;margin-bottom:4px;'>"
                 f"<img src='{place_url(message.id)}' /></p>")
    if message.objects:
        body += f"<p align='{align}' style='margin-top:6px;margin-bottom:0;'>{commands(message.objects)}</p>"
    footer = (f"<p align='{align}' style='margin-top:6px;margin-bottom:12px;'>"
              f"{commands(message.actions)}{action}</p>")
    return header + body + footer
