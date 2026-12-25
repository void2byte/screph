"""Canonical groups offered next to their visible member, without copying names."""

import hashlib
import json

from PySide6.QtCore import QCoreApplication

from feedback.collection_policy import collection_identity
from screen_selector.selector.domain.selection_subject import SelectionSubject
from ui_common.context_picker.contracts import TargetRef, canonical_bytes
from ui_common.context_picker.owner_capture import OwnerRead, owner_candidate

from .projection import canvas_rect
from .snapshot import freshness, owner_ref, owner_value


def members(controller, group):
    if not 1 <= len(group.members) <= 256:
        raise ValueError("The group exceeds the bounded feedback projection")
    result = []
    for member in group.members:
        subject = SelectionSubject(member.target_kind, member.target_ref)
        value = owner_value(controller, subject)
        result.append((subject, value, owner_ref(controller, subject, value)))
    return tuple(result)


def read_group(provider, group_id, source):
    _, controller, view = provider._owners()
    group = getattr(controller, "markup_groups_map", {}).get(group_id)
    if group is None:
        raise ValueError("The canonical group is unavailable")
    rows = members(controller, group)
    project_id = rows[0][2].project_id
    identities = [json.loads(target.key) for _, _, target in rows]
    payload = {"schema": "selector-group-feedback.v1", "source": source, "group_id": group.id,
               "group_kind": group.group_kind if group.group_kind in ("collection", "sequence") else "other",
               "member_count": len(rows),
               "element_count": sum(subject.kind.value == "element" for subject, _, _ in rows),
               "feature_count": sum(subject.kind.value == "feature" for subject, _, _ in rows),
               "membership_sha256": hashlib.sha256(canonical_bytes(identities)).hexdigest(),
               "revision_status": "unknown"}
    key, revision = collection_identity("selector", payload, project_id)
    rect = canvas_rect(view, rows[0][1], rows[0][0].kind.value)
    token = (id(controller), id(group), tuple((id(value), freshness(controller, view, subject, value))
                                             for subject, value, _ in rows))
    return OwnerRead(TargetRef("domain", "selector", key, revision, project_id),
                     QCoreApplication.translate("SelectorFeedback", "Группа (%1)").replace("%1", str(len(rows))),
                     canonical_bytes(payload).decode("utf-8"), rect, token)


def candidate(provider, group_id, surface_id, source):
    return owner_candidate(surface_id, f"selector:group:{group_id}",
                           lambda: read_group(provider, group_id, source))


def related_candidates(provider, subjects, surface_id, source):
    _, controller, _ = provider._owners()
    groups = getattr(controller, "markup_groups_map", {})
    # Fail closed instead of letting a hover traverse an unbounded project.
    if len(groups) > 1024:
        return ()
    selected = {(item.kind.value, item.id) for item in subjects}
    matches = []
    for group in groups.values():
        if not 1 <= len(group.members) <= 256:
            continue
        refs = {member.ref for member in group.members}
        if selected and ((refs == selected) if source == "selection" else bool(refs & selected)):
            matches.append(group.id)
            if len(matches) + len(subjects) > 64:
                raise ValueError("Too many overlapping group targets")
    return tuple(candidate(provider, group_id, surface_id, source) for group_id in matches)
