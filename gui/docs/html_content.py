"""Extract rendered site help without depending on Django or a browser engine."""

from __future__ import annotations

from dataclasses import dataclass, field
from html import escape
from html.parser import HTMLParser
import re
from urllib.parse import urljoin, urlparse

from .media import normalize_media_url

LANGUAGES = ("ru", "en", "zh-hans")
VOID_TAGS = {
    "area",
    "base",
    "br",
    "col",
    "embed",
    "hr",
    "img",
    "input",
    "link",
    "meta",
    "param",
    "source",
    "track",
    "wbr",
}
DROP_TAGS = {
    "script",
    "style",
    "iframe",
    "object",
    "embed",
    "form",
    "button",
    "input",
    "svg",
    "source",
}
SAFE_TAGS = {
    "div",
    "span",
    "p",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "a",
    "b",
    "strong",
    "em",
    "i",
    "u",
    "s",
    "br",
    "hr",
    "ul",
    "ol",
    "li",
    "pre",
    "code",
    "blockquote",
    "table",
    "thead",
    "tbody",
    "tfoot",
    "tr",
    "th",
    "td",
    "dl",
    "dt",
    "dd",
    "sup",
    "sub",
    "img",
}


def language_key(code: str) -> str:
    code = code.lower().replace("_", "-")
    return (
        "zh-hans" if code.startswith("zh") else "ru" if code.startswith("ru") else "en"
    )


@dataclass
class Node:
    tag: str
    attrs: dict[str, str] = field(default_factory=dict)
    children: list[Node | str] = field(default_factory=list)

    def walk(self):
        yield self
        for child in self.children:
            if isinstance(child, Node):
                yield from child.walk()

    def text(self) -> str:
        return re.sub(
            r"\s+",
            " ",
            "".join(c.text() if isinstance(c, Node) else c for c in self.children),
        ).strip()


class DocumentParser(HTMLParser):
    def __init__(self, markup: str):
        super().__init__(convert_charrefs=True)
        self.root = Node("root")
        self.stack = [self.root]
        self.feed(markup)
        self.close()

    def handle_starttag(self, tag, attrs):
        node = Node(tag, dict((k, v or "") for k, v in attrs))
        self.stack[-1].children.append(node)
        if tag not in VOID_TAGS:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in VOID_TAGS:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index].tag == tag:
                del self.stack[index:]
                return

    def handle_data(self, data):
        self.stack[-1].children.append(data)


def normalize_href(href: str, page_keys: set[str], language: str) -> str | None:
    href = href.strip()
    if not href:
        return None
    if href.startswith("#"):
        return href
    parsed = urlparse(href)
    if parsed.scheme == "docs":
        return href if parsed.netloc in page_keys else None
    if parsed.scheme not in {"", "http", "https"}:
        return None
    absolute = urljoin(f"https://screph.com/{language}/documentation/", href)
    parsed = urlparse(absolute)
    if parsed.hostname in {"screph.com", "www.screph.com"}:
        parts = parsed.path.strip("/").split("/")
        if parts[0] in LANGUAGES:
            parts = parts[1:]
        key = None
        if parts == ["documentation"]:
            key = "index"
        elif len(parts) == 2 and parts[0] == "documentation":
            key = parts[1].removesuffix(".html")
        if key in page_keys:
            return f"docs://{key}" + (f"#{parsed.fragment}" if parsed.fragment else "")
    return absolute


def render_node(
    node: Node | str, page_keys: set[str], language: str, hidden=frozenset()
) -> str:
    if isinstance(node, str):
        return escape(node)
    if (
        node.tag in DROP_TAGS
        or node.attrs.get("id") in hidden
        or node.attrs.get("name") in hidden
    ):
        return ""
    # Old bilingual markup must not silently masquerade as Chinese help.
    lang = node.attrs.get("lang")
    if lang and language_key(lang) != language:
        return ""
    tag = node.tag if node.tag in SAFE_TAGS else "div"
    attributes = []
    for name in ("id", "name", "colspan", "rowspan"):
        if value := node.attrs.get(name):
            attributes.append(f'{name}="{escape(value, quote=True)}"')
    if node.tag == "a" and (
        href := normalize_href(node.attrs.get("href", ""), page_keys, language)
    ):
        attributes.append(f'href="{escape(href, quote=True)}"')
    if node.tag == "img":
        source = normalize_media_url(node.attrs.get("src", ""))
        if source is None:
            raise ValueError("Unsupported documentation image source")
        attributes.extend((f'src="{escape(source, quote=True)}"',
                           f'alt="{escape(node.attrs.get("alt", ""), quote=True)}"'))
        for dimension in ("width", "height"):
            value = node.attrs.get(dimension, "")
            if value.isascii() and value.isdigit() and 0 < int(value) <= 8192:
                attributes.append(f'{dimension}="{int(value)}"')
    anchor = node.attrs.get("id")
    prefix = f'<a name="{escape(anchor, quote=True)}"></a>' if anchor else ""
    start = f"<{tag}" + (" " + " ".join(attributes) if attributes else "") + ">"
    body = "".join(render_node(c, page_keys, language, hidden) for c in node.children)
    return prefix + start + ("" if tag in VOID_TAGS else body + f"</{tag}>")


def media_urls(markup: str) -> set[str]:
    """Images and their full-size links share one finite resource set."""
    urls = set()
    for node in DocumentParser(markup).root.walk():
        if node.tag == "img":
            source = normalize_media_url(node.attrs.get("src", ""))
            if source is None:
                raise ValueError("Unsupported documentation image source")
            urls.add(source)
        elif node.tag == "a":
            source = normalize_media_url(node.attrs.get("href", ""))
            if source is not None:
                urls.add(source)
    return urls


def extract_content(
    markup: str, language: str, page_keys: set[str]
) -> tuple[str, str, tuple[tuple[str, str], ...]]:
    if "{%" in markup or "{{" in markup:
        raise ValueError("Documentation must be rendered by Django before extraction")
    root = DocumentParser(markup).root
    document = next((n for n in root.walk() if n.tag == "html"), None)
    if document is None or document.attrs.get("lang", "").lower() != language:
        raise ValueError(f"Documentation language does not match {language}")
    containers = [
        n for n in root.walk() if "doc-content" in n.attrs.get("class", "").split()
    ]
    if len(containers) != 1:
        raise ValueError("Expected exactly one doc-content container")
    content = containers[0]
    if any(n.attrs.get("data-doc-scene") for n in content.walk()):
        raise ValueError("Interactive documentation requires the desktop representation")
    # Reject remaining bilingual source on the site; keep the valid bundled cache.
    if any(n.attrs.get("lang") in {"ru", "en"} for n in content.walk()):
        raise ValueError("Documentation still contains obsolete bilingual markup")
    headings = [n for n in content.walk() if n.tag == "h1"]
    if len(headings) != 1 or not headings[0].text():
        raise ValueError("Documentation must contain one nonempty h1")
    ids = [n.attrs["id"] for n in content.walk() if n.attrs.get("id")]
    if len(ids) != len(set(ids)):
        raise ValueError("Duplicate documentation anchors")
    sections = []

    def visit(node, section=None):
        if (
            node.tag in {"section", "article"}
            and "doc-section" in node.attrs.get("class", "").split()
        ):
            section = node
        if node.tag == "h2":
            anchor = node.attrs.get("id") or (
                section.attrs.get("id") if section else None
            )
            if not anchor:
                anchor = f"desktop-section-{len(sections) + 1}"
                while anchor in ids:
                    anchor += "-heading"
                (section if section is not None else node).attrs["id"] = anchor
                ids.append(anchor)
            title = node.text()
            if not title or anchor in {s[0] for s in sections}:
                raise ValueError("Empty or duplicate documentation section")
            sections.append((anchor, title))
        for child in node.children:
            if isinstance(child, Node):
                visit(child, section)

    visit(content)
    return (
        render_node(content, page_keys, language),
        headings[0].text(),
        tuple(sections),
    )
