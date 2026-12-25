"""Closed, bounded policy for explicitly attached live editor selections."""

import hashlib
import json
import re


MAX_EXCERPT_BYTES = 8192
MAX_CODE_OBSERVATION_BYTES = 16384


def validate_code_metadata(item, properties):
    target = item["target"]
    fields = {"schema", "host_token", "document_token", "generation", "document_version",
              "range", "excerpt", "excerpt_sha256", "language", "revision_status"}
    if (type(properties) is not dict or set(properties) != fields
            or properties["schema"] != "editor-feedback.v1"
            or properties["revision_status"] != "exact"
            or item["level"] != "code" or item["status"] != "ready"
            or target["kind"] != "code" or target["owner"] != "codegen"):
        raise ValueError("Unsupported editor feedback metadata")
    for name in ("host_token", "document_token"):
        if type(properties[name]) is not str or not re.fullmatch(r"[0-9a-f]{32}", properties[name]):
            raise ValueError("Invalid editor feedback identity")
    for name in ("generation", "document_version"):
        if type(properties[name]) is not int or not 1 <= properties[name] <= 2**53 - 1:
            raise ValueError("Invalid editor feedback revision")
    if (type(target["project_id"]) is not str
            or not re.fullmatch(r"[A-Za-z0-9_-]{1,256}", target["project_id"])
            or target["key"] != json.dumps([properties["host_token"], properties["document_token"]], separators=(",", ":"))
            or target["revision"] != f'{properties["generation"]}:{properties["document_version"]}'
            or item["surface_id"] != "codegen:" + properties["host_token"]):
        raise ValueError("Editor feedback reference mismatch")
    span = properties["range"]
    if (type(span) is not dict or set(span) != {"start_line", "start_column", "end_line", "end_column"}
            or any(type(value) is not int or not 1 <= value <= 2**31 - 1 for value in span.values())
            or (span["start_line"], span["start_column"]) >= (span["end_line"], span["end_column"])):
        raise ValueError("Invalid editor feedback range")
    text = properties["excerpt"]
    if type(text) is not str or not text:
        raise ValueError("An explicit nonempty code selection is required")
    try:
        encoded = text.encode("utf-8")
    except UnicodeError as exc:
        raise ValueError("Invalid editor selection encoding") from exc
    if len(encoded) > MAX_EXCERPT_BYTES or properties["excerpt_sha256"] != hashlib.sha256(encoded).hexdigest():
        raise ValueError("Editor selection digest or size mismatch")
    lines = re.split(r"\r\n|\r|\n", text)
    last_width = len(lines[-1].encode("utf-16-le")) // 2
    if (len(lines) != span["end_line"] - span["start_line"] + 1
            or last_width != span["end_column"] - (span["start_column"] if len(lines) == 1 else 1)):
        raise ValueError("Editor excerpt does not match its UTF-16 range")
    if type(properties["language"]) is not str or not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", properties["language"]):
        raise ValueError("Invalid editor language")
    if len(json.dumps(item, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) > MAX_CODE_OBSERVATION_BYTES:
        raise ValueError("Editor observation exceeds its size limit")
