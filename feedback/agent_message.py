"""A message to an agent as it leaves the draft. Qt-free.

The owner of each object gives its name, facts and call at this moment. They go to the agent only:
neither the draft nor what support receives ever holds them.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
from typing import Any

from ui_common.context_picker.contracts import Observation
from ui_common.context_picker.objects import DELETED, ObjectFacts, ObjectOwners, message_object

from .draft import AttachedObject, FeedbackDraft
from .text_references import observation_id, rewrite_links
from .ui_selection import project_ui_observation


@dataclass(frozen=True)
class GoneObject:
    number: int
    missing: int
    count: int  # above 1 for a set, of which some may still be there


@dataclass(frozen=True)
class AgentMessage:
    text: str
    objects: tuple[dict[str, Any], ...]
    gone: tuple[GoneObject, ...] = ()
    unattached: tuple[str, ...] = ()  # labels of links whose object is no longer in the draft

    @property
    def ready(self) -> bool:
        return not self.gone and not self.unattached


def agent_message(draft: FeedbackDraft, owners: ObjectOwners) -> AgentMessage:
    """Objects without a link in the text go too: the person attached them and sees them in the list."""
    answers = dict(zip((item.id for item in draft.observations),
                       owners.read([item.target for item in draft.observations]), strict=True))
    rows, gone = {}, []
    for item in draft.objects:
        missing = sum(answers[member.id][0] == DELETED for member in item.observations)
        if missing:
            gone.append(GoneObject(item.number, missing, len(item.observations)))
        members = [message_object(member.target, answers[member.id][1] or _captured(draft, member))
                   for member in item.observations]
        rows[item.id] = {"number": item.number, **(_set(item, members) if item.is_set else members[0])}
    unattached = []

    def named(link):
        identity = observation_id(link.url)
        if identity is None:
            return None
        if identity not in rows:
            unattached.append(link.label)
            return None
        label = " ".join(rows[identity]["label"].split()).replace("[", "(").replace("]", ")")
        return f"[{rows[identity]['number']}: {label}]"

    text = rewrite_links(draft.text, named)
    return AgentMessage(text, tuple(rows.values()), tuple(gone), tuple(reversed(unattached)))


def _set(item: AttachedObject, members: list[dict[str, Any]]) -> dict[str, Any]:
    return {"kind": "set", "label": item.name, "count": len(members),
            "numbers": [member["facts"]["id"] for member in members if "id" in member["facts"]], "members": members}


def _captured(draft: FeedbackDraft, observation: Observation) -> ObjectFacts:
    """What was seen when the object was attached, when no window of its project answers for it."""
    if observation.target.kind == "ui":  # the person may have left out some of its properties
        observation = project_ui_observation(observation, draft.selected_fields(observation.id))
        size, position = observation.size, observation.position
        facts = {**({"size": {"width": size[0], "height": size[1]}} if size else {}),
                 **({"position": {"x": position[0], "y": position[1]}} if position else {})}
    else:
        facts = {}
    properties = json.loads(observation.properties_json)
    properties.pop("schema", None)
    return ObjectFacts(observation.target.kind, observation.label, {**properties, **facts})
