"""In-memory owner for a feedback message being prepared by the user."""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterable
from dataclasses import dataclass
from hashlib import sha256
from uuid import uuid4

from ui_common.context_picker.contracts import (
    MAX_SELECTION, ContextEnvelope, Observation, RuntimeIdentity, canonical_bytes)
from .media_contract import MediaDescriptor, validate_media_set
from .text_references import link_text, observation_id, observation_url, reference_ids, replace_reference, rewrite_links
from .ui_selection import (available_fields, default_fields, normalize_selected_fields,
                           project_ui_observation)


DRAFT_SCHEMA = "feedback-draft.v3"
# Bounds of the stored draft. How much a message may carry is for its recipient to say.
MAX_TEXT = 64_000
MAX_OBJECTS = MAX_SELECTION
MAX_OBJECT_BYTES = 1024 * 1024
MAX_DELIVERY_TEXT = 4000  # of support and of a new task of the Screph agent
MAX_LOCAL_PATH = 4096
MAX_REMOVED_PICTURES = 1000


def _text(value: object, maximum: int) -> str:
    if type(value) is not str or len(value) > maximum:
        raise ValueError("Invalid feedback draft text")
    return value


@dataclass(frozen=True)
class AttachedObject:
    """What the person attached at once; its number stands in the text, in the list and on the pictures."""

    number: int
    name: str
    observations: tuple[Observation, ...]  # several for a set of frames

    def __post_init__(self) -> None:
        if type(self.number) is not int or self.number < 1 or not _text(self.name, 1024):
            raise ValueError("Invalid attached object")
        if (type(self.observations) is not tuple or not self.observations
                or any(type(item) is not Observation for item in self.observations)):
            raise ValueError("Draft requires full captured observations")
        if self.is_set and any(item.target.kind != "domain" for item in self.observations):
            raise ValueError("Only objects of a project form a set")

    @property
    def id(self) -> str:
        """The observation to which its link in the text points."""
        return self.observations[0].id

    @property
    def label(self) -> str:
        return f"{self.number}: {self.name}"

    @property
    def is_set(self) -> bool:
        return len(self.observations) > 1

    @property
    def address(self) -> str:
        """Equal for the same thing attached again. A code file is not one thing: its selected range is.

        Neither is a control that the picker named by its path in the window: several may have the same path.
        """
        return sha256(canonical_bytes(sorted(
            [item.target.kind, item.target.owner, item.target.key, item.target.project_id,
             item.properties_json if item.target.kind == "code"
             else item.id if item.target.kind == "ui" and item.target.key.startswith("object:") else ""]
            for item in self.observations))).hexdigest()


class FeedbackDraft:
    def __init__(self, text: str = "", image_file_path: str = "", *,
                 observations: tuple[Observation, ...] = (),
                 media: tuple[MediaDescriptor, ...] = (),
                 draft_id: str | None = None, revision: int = 0, runtime=None,
                 inline_references: bool = False) -> None:
        self._text = _text(text, MAX_TEXT)
        self._image_file_path = _text(image_file_path, MAX_LOCAL_PATH)
        self._runtime = ContextEnvelope(runtime=runtime).runtime
        if type(inline_references) is not bool:
            raise ValueError("Invalid inline reference mode")
        self._inline_references = inline_references
        self._objects: tuple[AttachedObject, ...] = ()
        self._numbers: dict[str, int] = {}  # by address, of removed objects too: a number is never given twice
        self._media: tuple[MediaDescriptor, ...] = ()
        self._selected_ui_fields: dict[str, tuple[str, ...]] = {}
        self._with_pictures, self._removed_pictures = True, frozenset()
        self._attach(((item.label, (item,)) for item in observations), tuple(media))
        self._draft_id = _text(draft_id if draft_id is not None else uuid4().hex, 128)
        if not self._draft_id:
            raise ValueError("Empty feedback draft ID")
        if type(revision) is not int or revision < 0:
            raise ValueError("Invalid feedback draft revision")
        self._revision = revision
        self._listeners: list[Callable[[FeedbackDraft], None]] = []

    @property
    def text(self) -> str:
        return self._text

    @property
    def is_empty(self) -> bool:
        """Nothing is written and nothing is attached."""
        return not self._text.strip() and not self._objects

    @property
    def image_file_path(self) -> str:
        return self._image_file_path

    @property
    def objects(self) -> tuple[AttachedObject, ...]:
        return self._objects

    def attached(self, identity: str) -> AttachedObject | None:
        """The object to which a link points."""
        return next((item for item in self._objects if item.id == identity), None)

    @property
    def observations(self) -> tuple[Observation, ...]:
        return _members(self._objects)

    @property
    def media(self) -> tuple[MediaDescriptor, ...]:
        return self._media

    @property
    def draft_id(self) -> str:
        return self._draft_id

    @property
    def revision(self) -> int:
        return self._revision

    @property
    def context(self) -> ContextEnvelope:
        return ContextEnvelope(self.observations, self._runtime)

    @property
    def inline_references(self) -> bool:
        return self._inline_references

    def set_inline_references(self, enabled: bool) -> None:
        if type(enabled) is not bool:
            raise ValueError("Invalid inline reference mode")
        if enabled != self._inline_references:
            self._inline_references = enabled
            self._changed()

    def selected_fields(self, observation_id: str) -> tuple[str, ...]:
        try:
            return self._selected_ui_fields[observation_id]
        except (KeyError, TypeError) as exc:
            raise ValueError("Unknown UI observation") from exc

    def set_selected_fields(self, observation_id: str, fields) -> None:
        observation = next((item for item in self.observations if item.id == observation_id), None)
        if observation is None or observation.target.kind != "ui":
            raise ValueError("Unknown UI observation")
        chosen = normalize_selected_fields(observation, fields)
        if chosen != self._selected_ui_fields[observation_id]:
            self._selected_ui_fields[observation_id] = chosen
            self._changed()

    @property
    def with_pictures(self) -> bool:
        """Whether pictures of the objects go to an agent; ``removed_pictures`` do not even then."""
        return self._with_pictures

    @property
    def removed_pictures(self) -> frozenset[tuple[str, str | int]]:
        return self._removed_pictures

    def choose_pictures(self, enabled: bool, removed: Iterable[tuple[str, str | int]] = ()) -> None:
        """The person's choice for this message; it lasts until the draft is cleared."""
        choice = _picture_choice(enabled, removed)
        if choice != (self._with_pictures, self._removed_pictures):
            self._with_pictures, self._removed_pictures = choice
            self._changed()

    def outgoing(self, *, everything: bool) -> tuple[AttachedObject, ...]:
        """A new task of the Screph agent gets the whole list. Support gets the objects to which the text refers:
        its chat shows no others."""
        referenced = reference_ids(self._text) if self._inline_references else frozenset()
        if not referenced <= {item.id for item in self._objects}:
            raise ValueError("Message refers to an unavailable observation")
        if everything or not self._inline_references:
            return self._objects
        return tuple(item for item in self._objects if item.id in referenced)

    def _context(self, objects: tuple[AttachedObject, ...]) -> ContextEnvelope:
        return ContextEnvelope(tuple(project_ui_observation(item, self._selected_ui_fields[item.id])
                                     if item.target.kind == "ui" else item for item in _members(objects)),
                               self._runtime)

    @property
    def task_context(self) -> ContextEnvelope:
        return self._context(self.outgoing(everything=True))

    @property
    def delivery_context(self) -> ContextEnvelope:
        return self._context(self.outgoing(everything=False))

    @property
    def delivery_media(self) -> tuple[MediaDescriptor, ...]:
        ids = {item.id for item in self.delivery_context.observations}
        return tuple(item for item in self._media if item.observation_id in ids)

    @property
    def delivery_text(self) -> str:
        """The text for a recipient that knows no sets: a link to each frame of a set."""
        sets = {item.id: item for item in self._objects if item.is_set}

        def frames(link):
            item = sets.get(observation_id(link.url))
            return item and " ".join(link_text(member.label, observation_url(member.id)) for member in item.observations)

        return rewrite_links(self._text, frames)

    def set_runtime(self, runtime) -> None:
        validated = ContextEnvelope(runtime=runtime).runtime
        if validated == self._runtime:
            return
        self._runtime = validated
        if self._objects:  # Without objects the facts are no part of the message.
            self._changed()

    def subscribe(self, callback: Callable[[FeedbackDraft], None]) -> None:
        if not callable(callback):
            raise TypeError("Feedback listener must be callable")
        if callback not in self._listeners:
            self._listeners.append(callback)

    def unsubscribe(self, callback: Callable[[FeedbackDraft], None]) -> None:
        if callback in self._listeners:
            self._listeners.remove(callback)

    def _changed(self) -> None:
        self._revision += 1
        for callback in tuple(self._listeners):
            try:
                callback(self)
            except Exception:
                # UI listeners must not roll back an already accepted edit.
                pass

    def set_text(self, value: str) -> None:
        value = _text(value, MAX_TEXT)
        if value != self._text:
            self._text = value
            self._changed()

    def set_image_file_path(self, value: str) -> None:
        value = _text(value, MAX_LOCAL_PATH)
        if value != self._image_file_path:
            self._image_file_path = value
            self._changed()

    def add_observations(self, observations: Iterable[Observation], *, media=()) -> None:
        """Each as an object of its own. The same thing attached again is seen anew under its number."""
        observations, media = tuple(observations), tuple(media)
        if any(type(item) is not Observation for item in observations):
            raise ValueError("Draft requires full captured observations")
        if observations or media:
            self.attach([(item.label, (item,)) for item in observations], media=media)

    def attach(self, objects: Iterable[tuple[str, tuple[Observation, ...]]], *, media=()) -> None:
        """Names and observations of objects; several observations make a set."""
        self._attach(objects, tuple(media))
        self._changed()

    def _attach(self, attached, media) -> None:
        objects = {item.number: item for item in self._objects}
        numbers, fields, text = dict(self._numbers), dict(self._selected_ui_fields), self._text
        for name, observations in attached:
            item = AttachedObject(max(numbers.values(), default=0) + 1, name, observations)
            item = AttachedObject(numbers.setdefault(item.address, item.number), name, observations)
            before = objects.get(item.number)
            if before is not None:
                text = replace_reference(text, before.id, item.id)
                if item.id != before.id and before.id in fields:
                    fields[item.id] = _kept(fields[before.id], observations[0])
            objects[item.number] = item
        self._accept(tuple(objects[number] for number in sorted(objects)), self._media + media, text, fields)
        self._numbers = numbers

    def _accept(self, objects, media, text, fields) -> None:
        """All or nothing: a refused change leaves the draft as it was."""
        observations = _members(objects)
        if len(observations) > MAX_OBJECTS:
            raise ValueError("Too many attached objects")
        if len({item.id for item in observations}) != len(observations):
            raise ValueError("Duplicate observation ID")
        if len(canonical_bytes([item.to_dict() for item in observations])) > MAX_OBJECT_BYTES:
            raise ValueError("Attached objects exceed the byte limit")
        fields = {item.id: normalize_selected_fields(
                      item, fields[item.id] if item.id in fields else default_fields(item))
                  for item in observations if item.target.kind == "ui"}
        validate_media_set(media, observations)
        self._text = _text(text, MAX_TEXT)
        self._objects, self._media, self._selected_ui_fields = objects, media, fields

    def _restore_fields(self, fields) -> None:
        if type(fields) is not dict or set(fields) != set(self._selected_ui_fields):
            raise ValueError("Selected UI fields do not match observations")
        self._accept(self._objects, self._media, self._text, fields)

    def remove(self, observation_id: str) -> None:
        """The whole object, a set with all its frames."""
        if type(observation_id) is not str:
            raise ValueError("Invalid observation ID")
        removed = next((item for item in self._objects
                        if any(member.id == observation_id for member in item.observations)), None)
        if removed is None:
            return
        ids = {item.id for item in removed.observations}
        self._accept(tuple(item for item in self._objects if item is not removed),
                     tuple(item for item in self._media if item.observation_id not in ids),
                     replace_reference(self._text, removed.id, None) if self._inline_references else self._text,
                     self._selected_ui_fields)
        self._changed()

    def drop(self, ids: Collection[str], set_name: Callable[[int], str]) -> None:
        """Observations wherever they are. What is left of a set keeps its number and its links."""
        if not any(item.id in ids for item in self.observations):
            return
        objects, numbers, text = {item.number: item for item in self._objects}, dict(self._numbers), self._text
        for item in self._objects:
            left = tuple(member for member in item.observations if member.id not in ids)
            if left == item.observations:
                continue
            del objects[item.number]
            if not left:
                text = replace_reference(text, item.id, None)
                continue
            now = AttachedObject(item.number, set_name(len(left)) if len(left) > 1 else left[0].label, left)
            other = numbers.get(now.address)
            if other in objects:  # the person has attached the rest anew
                now = objects[other]
            else:
                objects[item.number] = now
                numbers[now.address] = numbers.pop(item.address)
                if other is not None:  # of a removed object: nobody gets it again
                    numbers[item.address] = other
            text = _renamed(text, item, now)
        self._accept(tuple(objects[number] for number in sorted(objects)),
                     tuple(item for item in self._media if item.observation_id not in ids), text,
                     self._selected_ui_fields)
        self._numbers = numbers
        self._changed()

    def replace_observation(self, original: Observation, updated: Observation, *,
                            expected_draft_id: str, expected_revision: int) -> None:
        """Compare-and-replace one snapshot; its prior media approval is revoked."""
        # Keep this state owner Qt-free, including its identity check.
        a, b = original.target, updated.target
        if (self._draft_id != expected_draft_id or self._revision != expected_revision
                or original not in self.observations):
            raise ValueError("The feedback draft changed during refresh")
        if (updated.id == original.id or updated.status != "ready"
                or (a.kind, a.owner, a.key, a.project_id, original.surface_id, original.level)
                != (b.kind, b.owner, b.key, b.project_id, updated.surface_id, updated.level)):
            raise ValueError("Refresh must replace the same entity with a new observation")
        if type(updated) is not Observation:
            raise ValueError("Refresh requires a full captured observation")
        fields = dict(self._selected_ui_fields)
        if original.id in fields:
            fields[updated.id] = _kept(fields[original.id], updated)
        before = self._objects
        self._accept(tuple(AttachedObject(item.number, item.name if item.is_set else updated.label, tuple(
                                              updated if member.id == original.id else member
                                              for member in item.observations))
                           if original in item.observations else item for item in self._objects),
                     tuple(item for item in self._media if item.observation_id != original.id),
                     replace_reference(self._text, original.id, updated.id) if self._inline_references else self._text,
                     fields)
        addresses = {item.address: now.address for item, now in zip(before, self._objects)}
        self._numbers = {addresses.get(address, address): number for address, number in self._numbers.items()}
        self._changed()

    def clear(self) -> None:
        if self._text or self._image_file_path or self._numbers:
            self._text = ""
            self._image_file_path = ""
            self._objects, self._media = (), ()
            self._numbers, self._selected_ui_fields = {}, {}
            self._with_pictures, self._removed_pictures = True, frozenset()
            self._changed()

    def to_dict(self) -> dict[str, object]:
        return {"schema": DRAFT_SCHEMA, "draft_id": self._draft_id,
                "revision": self._revision, "text": self._text,
                "image_file_path": self._image_file_path,
                "objects": [{"number": item.number, "name": item.name,
                             "observations": [member.to_dict() for member in item.observations]}
                            for item in self._objects],
                "numbers": dict(self._numbers),
                "runtime": self._runtime.to_dict() if self._runtime is not None else None,
                "media": [item.to_dict() for item in self._media],
                "selected_ui_fields": {key: list(value) for key, value in self._selected_ui_fields.items()},
                "inline_references": self._inline_references, "with_pictures": self._with_pictures,
                "removed_pictures": sorted(map(list, self._removed_pictures), key=str)}

    @classmethod
    def from_dict(cls, value: object) -> FeedbackDraft:
        if type(value) is not dict:
            raise ValueError("Unsupported feedback draft schema")
        if value.get("schema") != DRAFT_SCHEMA:
            return cls._from_unnumbered(value)
        if set(value) != {"schema", "draft_id", "revision", "text", "image_file_path", "objects", "numbers",
                          "runtime", "media", "selected_ui_fields", "inline_references", "with_pictures",
                          "removed_pictures"}:
            raise ValueError("Unsupported feedback draft fields")
        numbers = value["numbers"]
        if (type(numbers) is not dict or any(type(item) is not int or item < 1 for item in numbers.values())
                or len(set(numbers.values())) != len(numbers)
                or any(type(value[name]) is not list for name in ("objects", "media", "removed_pictures"))):
            raise ValueError("Invalid feedback draft objects")
        runtime = value["runtime"]
        draft = cls(value["text"], value["image_file_path"], draft_id=value["draft_id"], revision=value["revision"],
                    runtime=RuntimeIdentity.from_dict(runtime) if runtime is not None else None,
                    inline_references=value["inline_references"])
        try:
            objects = tuple(AttachedObject(item["number"], item["name"], tuple(
                Observation.from_dict(member) for member in item["observations"])) for item in value["objects"])
        except (KeyError, TypeError) as exc:
            raise ValueError("Invalid attached object") from exc
        if (any(numbers.get(item.address) != item.number for item in objects)
                or len({item.number for item in objects}) != len(objects)):
            raise ValueError("Attached objects do not match their numbers")
        draft._accept(objects, tuple(MediaDescriptor.from_dict(item) for item in value["media"]), draft._text, {})
        draft._numbers = dict(numbers)
        draft._restore_fields(value["selected_ui_fields"])
        draft._with_pictures, draft._removed_pictures = _picture_choice(value["with_pictures"], value["removed_pictures"])
        return draft

    @classmethod
    def _from_unnumbered(cls, value: dict) -> FeedbackDraft:
        """A draft saved before objects had numbers: they get them in their order, in the text too."""
        common = {"schema", "draft_id", "revision", "text", "image_file_path", "context"}
        names = common | {"selected_ui_fields", "inline_references"}
        if not (value.get("schema") == "feedback-draft.v2" and set(value) in (names, names | {"media"})
                or value.get("schema") == "feedback-draft.v1" and set(value) in (common, common | {"media"})):
            raise ValueError("Unsupported feedback draft schema")
        raw_media = value.get("media", [])
        if type(raw_media) is not list:
            raise ValueError("Invalid draft media")
        context = ContextEnvelope.from_dict(value["context"])
        draft = cls(value["text"], value["image_file_path"],
                    observations=context.observations, draft_id=value["draft_id"],
                    media=tuple(MediaDescriptor.from_dict(item) for item in raw_media),
                    revision=value["revision"], runtime=context.runtime,
                    inline_references=value.get("inline_references", False))
        # It could hold the same thing twice, and now that is one object.
        fields = value.get("selected_ui_fields") or {}
        draft._restore_fields({identity: fields.get(identity, chosen)
                               for identity, chosen in draft._selected_ui_fields.items()})
        numbers = {item.id: item.number for item in draft.objects}

        def numbered(link):
            identity = observation_id(link.url)
            return link_text(f"{numbers[identity]}: {link.label}", link.url) if identity in numbers else None

        draft._text = _text(rewrite_links(draft._text, numbered), MAX_TEXT)
        return draft


def _members(objects) -> tuple[Observation, ...]:
    return tuple(member for item in objects for member in item.observations)


def _renamed(text, before, now) -> str:
    """The links to ``before`` lead to ``now``. Those in the person's own words keep them."""
    def name(link):
        if observation_id(link.url) != before.id:
            return None
        return link_text(now.label if link.label == before.label else link.label, observation_url(now.id))

    return rewrite_links(text, name)


def _picture_choice(enabled, removed) -> tuple[bool, frozenset]:
    removed = tuple(removed)
    if (type(enabled) is not bool or len(removed) > MAX_REMOVED_PICTURES
            or any(type(key) not in (tuple, list) or len(key) != 2 or type(key[0]) is not str
                   or type(key[1]) not in (str, int) for key in removed)):
        raise ValueError("Invalid choice of pictures")
    return enabled, frozenset(map(tuple, removed))


def _kept(fields, observation) -> tuple[str, ...]:
    return tuple(field for field in fields if field in available_fields(observation))
