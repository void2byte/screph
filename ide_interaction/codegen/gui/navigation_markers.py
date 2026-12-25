"""Presentation of verified source links as one compact action per code line."""
from __future__ import annotations

from ..navigation.contracts import CodeAnchor, text_digest


MAX_INLINE_LINKS = 2_000


def _bounded_text(value: str, units: int) -> str:
    encoded = value.encode("utf-16-le", errors="replace")
    if len(encoded) <= units * 2:
        return value
    return encoded[:(units - 1) * 2].decode("utf-16-le", errors="ignore") + "…"


def current_file_links(index, path: str, text: str):
    """Never project ranges from an older saved file onto an edited buffer."""
    digest = text_digest(text)
    keys = {node.key for node in index.catalog.nodes}
    return tuple(link for link in index.links
                 if isinstance(link.anchor, CodeAnchor)
                 and link.anchor.path == path
                 and link.anchor.text_sha256 == digest
                 and link.object_ref.key in keys)


def inline_links(links, catalog, translate):
    nodes = {node.key: node for node in catalog.nodes}
    grouped = {}
    for link in links:
        grouped.setdefault(link.anchor.range.start_line, []).append(link)
    markers = []
    for line in sorted(grouped)[:MAX_INLINE_LINKS]:
        values = sorted(grouped[line], key=lambda item: (
            item.indirect, item.anchor.range.start_column, item.object_ref.key))
        # The same object can have several roles or uses on a single line.
        refs = {link.object_ref.key: link.object_ref for link in values}
        labels = [_bounded_text(" ".join(nodes[key].label.split()) or ref.object_id, 80)
                  for key, ref in refs.items()]
        names = ", ".join(labels[:2])
        if len(labels) > 2:
            names = translate("{names} (+{count})").format(names=names, count=len(labels) - 2)
        details = []
        for key, ref in list(refs.items())[:12]:
            node = nodes[key]
            parent = nodes.get(node.parent_key)
            label = " / ".join(item.label for item in (parent, node) if item is not None)
            if ref.revision:
                label += " · " + ref.revision[:12]
            details.append(label[:240])
        if len(refs) > len(details):
            details.append(translate("Ещё объектов: {count}").format(count=len(refs) - len(details)))
        markers.append({
            "line": line,
            "column": min(link.anchor.range.start_column for link in values),
            "title": _bounded_text(translate("Canvas · {names}").format(names=names), 500),
            "tooltip": _bounded_text(translate("Открыть связанные объекты в Selector") + "\n" + "\n".join(details), 2000),
        })
    return markers
