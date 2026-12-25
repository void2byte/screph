"""Saved view adjustments of the person: the closed record of a signed change and two local fields."""

from __future__ import annotations

from runtime.program_changes.documents import MAX_VIEW_RECORDS, ChangeRefused, read_view_record

from .window_kinds import CLOSED_KINDS

RECORD_FIELDS = ("window", "target", "path", "operation", "value")


def record_part(item: dict) -> dict:
    return {name: item[name] for name in RECORD_FIELDS}


def adjustment_key(record: dict) -> tuple[str, str, str, str]:
    """What an adjustment decides. Two records with one key cannot both be in force."""
    return record["window"], record["target"], record["path"], record["operation"]


def own_adjustment(record: dict, *, caption: str = "", enabled: bool = True) -> dict:
    """``caption`` is the name that the control had, for the list while its window is closed.

    A record that is not enabled hides the same adjustment of a received change.
    """
    text = "".join(character if character.isprintable() else " " for character in caption)
    return {**read_view_record(record_part(record)), "enabled": enabled, "caption": text.strip()[:160]}


def valid_view_adjustments(value: object) -> bool:
    if not isinstance(value, list) or len(value) > MAX_VIEW_RECORDS:
        return False
    keys = set()
    for item in value:
        if (not isinstance(item, dict) or set(item) != {*RECORD_FIELDS, "enabled", "caption"}
                or type(item["enabled"]) is not bool or not isinstance(item["caption"], str)
                or len(item["caption"]) > 160 or not item["caption"].isprintable()):
            return False
        try:
            record = read_view_record(record_part(item))
        except ChangeRefused:
            return False
        if record["window"] in CLOSED_KINDS:
            return False
        keys.add(adjustment_key(record))
    return len(keys) == len(value)
