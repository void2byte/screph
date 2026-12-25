"""Line-oriented view of a canonical Selector project for ``git diff`` (textconv).

The canonical document is one compact JSON line, so Git cannot show what
changed. This view prints one block per object, sorted by identity, with one
``path: value`` line per field: a diff then names the element and the field.
It is a reading aid only; Git still stores and merges the original bytes.
"""
from __future__ import annotations

import json

SECTIONS = (
    ("gui_elements", "element"),
    ("edges", "edge"),
    ("source_images", "source_image"),
    ("image_features", "feature"),
    ("markup_groups", "group"),
    ("feature_matches", "feature_match"),
)
# Git shows the first capture group in a hunk header: the whole object line.
FUNCNAME_PATTERN = r"^((element|edge|source_image|feature|group|feature_match|field) .*)$"


def _sort_key(value):
    text = str(value)
    return (0, int(text), "") if text.isdigit() else (1, 0, text)


def _scalar(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _flatten(value, path, lines):
    if isinstance(value, dict) and value:
        for key in value:
            _flatten(value[key], f"{path}.{key}" if path else str(key), lines)
    elif isinstance(value, list) and value and any(isinstance(item, (dict, list)) for item in value):
        for index, item in enumerate(value):
            _flatten(item, f"{path}[{index}]", lines)
    else:
        lines.append(f"  {path}: {_scalar(value)}")


def render_project(document: dict) -> str:
    info = document.get("project_info") or {}
    lines = [f"# Screph project {info.get('name', '')} {info.get('project_id', '')} "
             f"schema {document.get('schema_version', '')}"]
    for section, singular in SECTIONS:
        items = document.get(section) or []
        for item in sorted(items, key=lambda i: _sort_key(i.get("id"))):
            lines.append("")
            if section == "edges":
                source, target = item.get("source") or {}, item.get("target") or {}
                lines.append(f"edge {item.get('id')} {item.get('edge_type', '')} "
                             f"{source.get('kind')}:{source.get('id')} -> {target.get('kind')}:{target.get('id')}")
            else:
                name = item.get("name")
                lines.append(f"{singular} {item.get('id')}" + (f" {_scalar(name)}" if name else ""))
            body = {key: value for key, value in item.items() if key not in ("id", "name")}
            _flatten(body, "", lines)
    sections = {name for name, _ in SECTIONS}
    for key, value in document.items():
        if key in sections:
            continue
        lines.append("")
        lines.append(f"field {key}")
        _flatten(value, "", lines)
    return "\n".join(lines) + "\n"
