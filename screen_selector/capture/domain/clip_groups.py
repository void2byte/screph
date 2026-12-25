"""Named project sections over durable clip identities; no new frame source."""

from copy import deepcopy


def normalize_clip_groups(groups, clips):
    if not isinstance(groups, (list, tuple)):
        raise ValueError("clip_groups must be a list")
    clip_map = {clip["clip_id"]: clip for clip in clips}
    result, ids, assigned = [], set(), set()
    fields = {"group_id", "label", "branch_element_id", "member_clip_ids", "entry_clip_id", "entry_frame_offset"}
    for raw in groups:
        if not isinstance(raw, dict) or set(raw) != fields:
            raise ValueError("clip_group fields invalid")
        row = deepcopy(raw)
        for name in ("group_id", "label", "branch_element_id", "entry_clip_id"):
            if not isinstance(row[name], str) or not row[name].strip():
                raise ValueError(f"clip_group {name} must be nonempty text")
        if row["group_id"] in ids:
            raise ValueError("duplicate clip_group ID")
        ids.add(row["group_id"])
        members = row["member_clip_ids"]
        if (not isinstance(members, list) or not members or any(not isinstance(m, str) for m in members)
                or len(set(members)) != len(members)):
            raise ValueError("clip_group members invalid")
        if not set(members) <= clip_map.keys():
            raise ValueError("clip_group references missing clip")
        if assigned.intersection(members):
            raise ValueError("clip belongs to multiple groups")
        assigned.update(members)
        entry = row["entry_clip_id"]
        offset = row["entry_frame_offset"]
        if entry not in members or type(offset) is not int or not 0 <= offset < clip_map[entry]["frame_count"]:
            raise ValueError("clip_group entry frame invalid")
        result.append(row)
    return result


def retain_clip_groups(groups, clips):
    """Explicit source edits remove missing members; retained clips keep roles."""
    clip_map = {clip["clip_id"]: clip for clip in clips}
    retained = []
    for raw in groups:
        row = deepcopy(raw)
        row["member_clip_ids"] = [key for key in row["member_clip_ids"] if key in clip_map]
        if not row["member_clip_ids"]:
            continue
        if row["entry_clip_id"] not in row["member_clip_ids"]:
            row["entry_clip_id"] = row["member_clip_ids"][0]
            row["entry_frame_offset"] = 0
        row["entry_frame_offset"] = min(row["entry_frame_offset"], clip_map[row["entry_clip_id"]]["frame_count"] - 1)
        retained.append(row)
    return normalize_clip_groups(retained, clips)
