"""Scalar paths shared by CV data operations and their bounded inspection UI."""
from __future__ import annotations

import json
from .values import CVValuePayload


def pointer_tokens(path):
    if not isinstance(path, str) or len(path) > 4096:
        raise ValueError("Data path must be a JSON pointer of at most 4096 characters.")
    if not path:
        return []
    if not path.startswith("/"):
        raise ValueError('Data path must start with "/", or be empty for the whole value.')
    tokens = path[1:].split("/")
    if len(tokens) > 32:
        raise ValueError("Data path nesting exceeds 32 levels.")
    for token in tokens:
        if "~" in token.replace("~0", "").replace("~1", ""):
            raise ValueError("Use ~0 for a tilde and ~1 for a slash in data keys.")
    return [token.replace("~1", "/").replace("~0", "~") for token in tokens]


def scalar_kind(value):
    if value is None:
        return "null"
    return {bool: "boolean", int: "number", float: "number", str: "text"}.get(type(value))


def scalar_at_path(payload, path):
    if not isinstance(payload, CVValuePayload):
        raise ValueError("A typed values payload is required.")
    value = payload.value
    for key in pointer_tokens(path):
        if isinstance(value, dict) and key in value:
            value = value[key]
        elif isinstance(value, list) and key.isascii() and key.isdecimal() and (key == "0" or not key.startswith("0")):
            index = int(key)
            if index >= len(value):
                raise ValueError("Data path array index is out of range.")
            value = value[index]
        else:
            raise ValueError("Data path does not exist in this result.")
    if scalar_kind(value) is None:
        raise ValueError("Data path must select a scalar; reduce arrays explicitly in Python.")
    return value


def scalar_field_suggestions(payload):
    """Describe at most 100 scalar fields, visiting at most 512 values.

    This is an inspection sample, never an executable input or inferred schema.
    Numeric ndarrays remain arrays; no implicit flattening or reduction.
    """
    if not isinstance(payload, CVValuePayload):
        return []
    fields, visited = [], 0

    def visit(value, path, depth):
        nonlocal visited
        if visited >= 512 or len(fields) >= 100:
            return
        visited += 1
        if depth > 32 or len(path) > 512:
            return
        kind = scalar_kind(value)
        if kind is not None:
            preview = value[:80] if isinstance(value, str) else value
            text = json.dumps(preview, ensure_ascii=False)
            fields.append({"path": path, "kind": kind, "preview": text[:80] + ("…" if len(text) > 80 or isinstance(value, str) and len(value) > 80 else "")})
        elif isinstance(value, (dict, list)):
            items = value.items() if isinstance(value, dict) else enumerate(value)
            for key, child in items:
                if visited >= 512 or len(fields) >= 100:
                    break
                if len(str(key)) > 512:
                    visited += 1
                    continue
                token = str(key).replace("~", "~0").replace("/", "~1")
                visit(child, path + "/" + token, depth + 1)
    visit(payload.value, "", 0)
    return fields
