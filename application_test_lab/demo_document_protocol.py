"""Finite acknowledgements for a live demonstration document saved by its owner."""

from copy import deepcopy
import re

from .demo_authoring import validate_script
from .demonstrations import DEMONSTRATIONS


def validate_document_request_id(value):
    if not isinstance(value, str) or re.fullmatch(r"[0-9a-f]{32}", value) is None:
        raise ValueError("Demonstration document request requires a UUID hex identifier")
    return value


def validate_document_ack(value):
    if not isinstance(value, dict):
        raise ValueError("Demonstration document acknowledgement must be an object")
    status = value.get("status")
    if not isinstance(status, str) or status not in {"saved", "rejected"}:
        raise ValueError("Unsupported demonstration document acknowledgement status")
    payload = "document" if status == "saved" else "error"
    if set(value) != {"request_id", "scenario_id", "status", payload}:
        raise ValueError("Unexpected demonstration document acknowledgement fields")
    validate_document_request_id(value["request_id"])
    identity = value["scenario_id"]
    if not isinstance(identity, str) or identity not in {item.scenario_id for item in DEMONSTRATIONS}:
        raise ValueError("Acknowledgement requires a known demonstration")
    if status == "saved":
        document = validate_script(value["document"])
        if document["scenario_id"] != identity:
            raise ValueError("Acknowledgement document belongs to another demonstration")
        return {**value, "document": document}
    error = value["error"]
    if not isinstance(error, str) or not error.strip() or len(error) > 2000:
        raise ValueError("Acknowledgement error must contain between 1 and 2000 characters")
    return deepcopy(value)
