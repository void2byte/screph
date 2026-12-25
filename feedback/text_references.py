"""Bounded inline links in support message text, without HTML or Qt state."""

from collections.abc import Callable
from dataclasses import dataclass
from html import escape
import re
from urllib.parse import quote, unquote, urlsplit

PREFIX = "screph-context:"
_LINK = re.compile(r"\[((?:\\[\\\[\]]|[^\[\]\\\r\n]){1,2048})\]\(([^\s()]{1,2048})\)")
_ADDRESS = re.compile(r"https?://[^\s<>()\[\]]{1,2048}")


def observation_url(observation_id: str) -> str:
    if type(observation_id) is not str or not 1 <= len(observation_id) <= 128:
        raise ValueError("Invalid observation link")
    return PREFIX + quote(observation_id, safe="")


def observation_id(url: str) -> str | None:
    if not url.startswith(PREFIX):
        return None
    try:
        value = unquote(url[len(PREFIX):], errors="strict")
        return value if observation_url(value) == url else None
    except (ValueError, UnicodeError):
        return None


def supported_url(url: str) -> bool:
    if observation_id(url) is not None:
        return True
    try:
        parsed = urlsplit(url)
        return (len(url) <= 2048 and parsed.scheme in {"http", "https"}
                and bool(parsed.hostname) and not parsed.username and not parsed.password
                and not any(char.isspace() or ord(char) < 32 or char in "()" for char in url))
    except ValueError:
        return False


def link_text(label: str, url: str) -> str:
    if not supported_url(url) or not label or any(char in label for char in "\r\n"):
        raise ValueError("Invalid message link")
    label = label.replace("\\", "\\\\").replace("[", "\\[").replace("]", "\\]")
    return f"[{label}]({url})"


@dataclass(frozen=True)
class MessageLink:
    start: int
    end: int
    label: str
    url: str


def links(text: str) -> tuple[MessageLink, ...]:
    return tuple(MessageLink(match.start(), match.end(), re.sub(r"\\([\\\[\]])", r"\1", match[1]), match[2])
                 for match in _LINK.finditer(text) if supported_url(match[2]))


def links_as_labels(text: str) -> str:
    """Plain text of a message for one-line summaries."""
    output, start = [], 0
    for link in links(text):
        output.extend((text[start:link.start], link.label))
        start = link.end
    return "".join((*output, text[start:]))


def reference_ids(text: str) -> frozenset[str]:
    return frozenset(identity for link in links(text)
                     if (identity := observation_id(link.url)) is not None)


def rewrite_links(text: str, rewrite: Callable[[MessageLink], str | None]) -> str:
    """``rewrite`` gives what stands in place of a link, or None to keep it."""
    for link in reversed(links(text)):
        replacement = rewrite(link)
        if replacement is not None:
            text = text[:link.start] + replacement + text[link.end:]
    return text


def replace_reference(text: str, old_id: str, new_id: str | None) -> str:
    """Refresh keeps sentence placement; removal only removes the reference."""
    def rewrite(link):
        if observation_id(link.url) != old_id:
            return None
        return link_text(link.label, observation_url(new_id)) if new_id is not None else ""

    return rewrite_links(text, rewrite)


def _plain_html(text: str) -> str:
    """Escaped text whose bare web addresses open like explicit links."""
    output, start = [], 0
    for match in _ADDRESS.finditer(text):
        # Punctuation that ends the sentence does not belong to the address.
        url = match[0].rstrip(".,;:!?'\"»”")
        if not supported_url(url):
            continue
        output.append(escape(text[start:match.start()]))
        output.append(f'<a href="{escape(url, quote=True)}">{escape(url)}</a>')
        start = match.start() + len(url)
    output.append(escape(text[start:]))
    return "".join(output)


def message_html(text: str) -> str:
    """Render web links and names of attached objects; other content is escaped literal text.

    An object reference has nothing to open in a delivered message, so its label
    is emphasized instead of looking like a dead link.
    """
    output, start = [], 0
    for link in links(text):
        output.append(_plain_html(text[start:link.start]))
        if observation_id(link.url) is not None:
            output.append(f"<b>{escape(link.label)}</b>")
        else:
            output.append(f'<a href="{escape(link.url, quote=True)}">{escape(link.label)}</a>')
        start = link.end
    output.append(_plain_html(text[start:]))
    return "".join(output).replace("\n", "<br>")
