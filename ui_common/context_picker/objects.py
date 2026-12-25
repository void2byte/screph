"""Objects a person shows to an agent: their address, what the owner says of them, what has changed since.

An owner registers a reader under the ``TargetRef.owner`` it issues. What a reader says goes to agents only:
names and descriptions never enter an ``Observation``, because support receives those as well. Qt-free.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from hashlib import sha256
import json
import logging
from typing import Any, Mapping, Protocol, Sequence
from urllib.parse import quote, unquote
from weakref import ref

from .contracts import TargetRef, canonical_bytes

logger = logging.getLogger(__name__)

PREFIX = "screph://object/"
SAME, CHANGED, DELETED, OTHER_PROJECT, UNAVAILABLE = (
    "same", "changed", "deleted", "other_project", "unavailable")


@dataclass(frozen=True, slots=True)
class ObjectFacts:
    kind: str  # frame, area, feature, relation, group, match, image_series_entry, image, place, range, step, run
    label: str  # as it stands in the text of the message
    facts: Mapping[str, Any]  # JSON values, see ``changed_facts``
    call: Mapping[str, Any] = field(default_factory=dict)  # action and arguments that read or change it
    captured_text: str = ""  # recognized from its picture: data, not words of the person


@dataclass(frozen=True, slots=True)
class ObjectPicture:
    """The picture on which the person sees the object now."""

    image: Any  # QImage, nobody draws on it, so a worker may read it; or the Path of a file, for the worker to read
    bounds: tuple[float, float, float, float] | None  # x, y, width, height of the object; None: all of it
    frame: Mapping[str, Any]  # what the picture is; objects with an equal frame share one overview
    sample: ObjectPicture | None = None  # what the object was found by or made from, shown beside it


class ObjectReader(Protocol):
    """Reads objects of one window in the GUI thread. All addresses of a call belong to its project."""

    def project_id(self) -> str:
        """The open project, "" when the window is closed."""

    def find(self, reference: Mapping[str, Any]) -> TargetRef | None:
        """The object which an agent names as the owner's tools do, for example by object_kind and id."""

    def read(self, targets: Sequence[TargetRef]) -> Sequence[ObjectFacts | str | None]:
        """None for an object that is no longer there. A similar one never takes its place.

        ``UNAVAILABLE`` for one that may still be there but is not open now.
        """

    def pictures(self, targets: Sequence[TargetRef]) -> Sequence[ObjectPicture | None]: ...

    def reveal(self, target: TargetRef) -> None:
        """Changes nothing in the project. Raises ``ValueError`` when the object cannot be shown now."""


class ObjectOwners:
    def __init__(self) -> None:
        self._readers: dict[str, list[ref]] = {}

    def register(self, owner: str, reader: ObjectReader) -> None:
        """The reader is held weakly: it lives as long as the window whose objects it reads."""
        alive = [item for item in self._readers.get(owner, ()) if item() is not None]
        self._readers[owner] = [*alive, ref(reader)]

    def find(self, reference: Mapping[str, Any]) -> TargetRef | None:
        """The object named by its ``address`` or in the words of its owner's tools."""
        if "address" in reference:
            try:
                target = object_target(str(reference["address"]))
            except ValueError:
                return None
            return target if self.read([target])[0][0] == SAME else None
        for readers in self._readers.values():
            for item in readers:
                reader = item()
                if reader is not None and reader.project_id() and (target := reader.find(reference)) is not None:
                    return target
        return None

    def read(self, targets: Sequence[TargetRef]) -> list[tuple[str, ObjectFacts | None]]:
        """``same`` and the facts of each object, or why there are none."""
        return self._ask(targets, "read", DELETED)

    def pictures(self, targets: Sequence[TargetRef]) -> list[ObjectPicture | None]:
        return [picture for _state, picture in self._ask(targets, "pictures", UNAVAILABLE)]

    def reveal(self, target: TargetRef) -> str:
        """``same`` when its window shows the object now, otherwise why there is nothing to show."""
        ((state, _facts),) = self.read([target])
        if state == SAME:
            self._reader(target.owner, target.project_id)[0].reveal(target)
        return state

    def resolve(self, objects: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
        """Objects of a message as they are now, with their ``state`` and the names of the changed facts."""
        single = iter(self.read([TargetRef.from_dict(item["target"]) for item in objects if "members" not in item]))
        rows = []
        for item in objects:
            if "members" in item:
                members = self.resolve(item["members"])
                same = all(member["state"] == SAME for member in members)
                rows.append({**item, "members": members, "state": SAME if same else CHANGED})
                continue
            state, now = next(single)
            row = {**item, "state": state}
            if now is not None:
                row.update(described(now))
                if changed := changed_facts(item["facts"], row["facts"]):
                    row.update(state=CHANGED, changed=changed)
            rows.append(row)
        return rows

    def _reader(self, owner: str, project_id: str) -> tuple[ObjectReader | None, str]:
        others = False
        for item in self._readers.get(owner, ()):
            reader = item()
            opened = reader.project_id() if reader is not None else ""
            if opened and opened == project_id:
                return reader, SAME
            others |= bool(opened)
        return None, OTHER_PROJECT if others and project_id else UNAVAILABLE

    def _ask(self, targets: Sequence[TargetRef], question: str, missing: str) -> list[tuple[str, Any]]:
        """One call for all objects of a window: reading a hundred frames costs little more than one."""
        places: dict[tuple[str, str], list[int]] = {}
        for index, target in enumerate(targets):
            places.setdefault((target.owner, target.project_id), []).append(index)
        answers: list[tuple[str, Any]] = [(UNAVAILABLE, None)] * len(targets)
        for (owner, project_id), indexes in places.items():
            reader, state = self._reader(owner, project_id)
            values: Sequence[Any] = [None] * len(indexes)
            if reader is not None:
                try:
                    values, state = getattr(reader, question)([targets[index] for index in indexes]), missing
                except Exception:  # an owner's defect must not lose the message
                    logger.exception("message_objects.%s_failed owner=%s", question, owner)
                    state = UNAVAILABLE
            for index, value in zip(indexes, values, strict=True):
                if value == UNAVAILABLE:
                    continue
                answers[index] = (state if value is None else SAME, value)
        return answers


def message_object(target: TargetRef, facts: ObjectFacts) -> dict[str, Any]:
    """An object as a message stores it; the message adds its ``number``.

    The agent does not see ``target``: that is how the program finds the object again.
    """
    return {**described(facts), "address": object_address(target), "target": target.to_dict()}


def described(facts: ObjectFacts) -> dict[str, Any]:
    """The part of a message object that its owner gives, as it is stored and compared."""
    row = {"kind": facts.kind, "label": facts.label, "facts": facts.facts, "call": facts.call}
    if facts.captured_text:
        row["captured_text"] = facts.captured_text
    return json.loads(json.dumps(row, allow_nan=False))


def changed_facts(before: Mapping[str, Any], after: Mapping[str, Any]) -> list[str]:
    """Names of the facts that differ. One with ``"state": "unavailable"`` could not be read: it proves no change."""
    def unread(value):
        return isinstance(value, Mapping) and value.get("state") == UNAVAILABLE

    return sorted(name for name in before.keys() | after.keys() if before.get(name) != after.get(name)
                  and not unread(before.get(name)) and not unread(after.get(name)))


def fingerprint(value: Any) -> str:
    """Stands in the facts for a JSON value too long or too private to be there: another value is seen to be another."""
    return sha256(canonical_bytes(value)).hexdigest()[:12]


def object_address(target: TargetRef) -> str:
    """One string by which an agent names a domain object; a button or a code file has none."""
    if target.kind != "domain":
        return ""
    parts = (target.owner, target.project_id, *json.loads(target.key))  # every owner's key is a JSON list
    return PREFIX + "/".join(quote(part if _is_plain(part) else json.dumps(part, ensure_ascii=False), safe="")
                             for part in parts)


def object_target(address: str) -> TargetRef:
    """Raises ``ValueError`` for anything ``object_address`` could not have made."""
    if not address.startswith(PREFIX):
        raise ValueError("Not an object address")
    parts = [unquote(part, errors="strict") for part in address[len(PREFIX):].split("/")]
    owner, project_id, *key = [part if _is_plain(part) else json.loads(part) for part in parts]
    return TargetRef("domain", owner, json.dumps(key, ensure_ascii=False, separators=(",", ":")),
                     project_id=project_id)


def _is_plain(part: Any) -> bool:
    """Text which cannot be mistaken for a number, null or a quoted string."""
    if not isinstance(part, str) or not part:
        return False
    try:
        json.loads(part)
    except ValueError:
        return True
    return False


_owners = ObjectOwners()


def object_owners() -> ObjectOwners:
    """The owners of this program."""
    return _owners
