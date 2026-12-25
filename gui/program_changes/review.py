"""What a review and the list show, prepared outside the interface thread. No Qt."""

from __future__ import annotations

from dataclasses import dataclass
import difflib
from pathlib import Path

from runtime.program_changes.documents import (MAX_FILE_BYTES, MAX_SIGNED_BYTES, ChangeRefused, ProgramChange,
                                               need, read_json)
from runtime.program_changes.overlay import check_base
from runtime.program_changes.store import ChangeRecord, ChangeStore


@dataclass(frozen=True, slots=True)
class FileDifference:
    path: str
    added: bool
    lines: str  # a unified difference without its two header lines; empty: the files are equal


@dataclass(frozen=True, slots=True)
class ChangeReview:
    record: ChangeRecord
    change: ProgramChange
    signers: tuple[str, ...]
    files: tuple[FileDifference, ...]
    problem: tuple[str, str] | None  # why it does not fit the files of this copy


@dataclass(frozen=True, slots=True)
class ReceivedChange:
    """One line of the list. ``running``: this process was started with the change."""

    record: ChangeRecord
    running: bool = False
    problem: tuple[str, str] | None = None
    refused: tuple[str, str] | None = None  # at the start of this process, and it still stands
    shipped_in: str = ""  # version of the program that already contains the change
    elsewhere: bool = False  # the open conversation does not know the request, so a recall will not arrive

    @property
    def outgrown(self) -> bool:
        """The files moved on because the change became a part of the program."""
        reason = self.problem or self.refused
        return bool(self.shipped_in and reason and reason[0] == "base_changed")


# A refusal about files ends with its reason: the next start will take the change.
_ABOUT_FILES = ("base_changed", "base_unreadable", "change_already_included", "package_missing", "package_damaged",
                "package_unreadable")


def _visible(line: str) -> str:
    """A character that nobody sees must not hide what the code does."""
    if line.isprintable():
        return line
    return "".join(char if char.isprintable() or char == "\t" else f"\\u{ord(char):04x}" for char in line)


def _difference(before: str, after: str) -> str:
    # Only real line ends: splitlines() would also hide a form feed or a line separator.
    old, new = ([_visible(line) for line in text.replace("\r\n", "\n").split("\n")] for text in (before, after))
    return "\n".join(list(difflib.unified_diff(old, new, lineterm="", n=3))[2:])


def _current_text(path: Path) -> str:
    try:
        if path.stat().st_size > 2 * MAX_FILE_BYTES:
            return ""
        return path.read_bytes().decode("utf-8-sig", "replace")
    except OSError:
        return ""


def _differences(root: Path, change: ProgramChange) -> tuple[FileDifference, ...]:
    files = [FileDifference(item.path, item.base_sha256 is None,
                            _difference(_current_text(root / item.path), item.content.decode("utf-8", "replace")))
             for item in change.modules]
    if change.extension is not None:
        files += [FileDifference(f"{change.extension.id}/{name}", True,
                                 _difference("", data.decode("utf-8", "replace")))
                  for name, data in change.extension.files.items()]
    return tuple(files)


def signers(data: bytes, store: ChangeStore) -> tuple[str, ...]:
    """Names of the keys whose signature is right. The file may name a key that did not sign it."""
    from base64 import b64decode

    from runtime.program_changes.signatures import verify_signature

    item, found = read_json(data, MAX_SIGNED_BYTES), []
    payload = b64decode(item["payload"])
    for entry in item["signatures"]:
        blob = store.trust.keys.get(entry["key"])
        try:
            if blob is not None:
                verify_signature(entry["signature"], payload, blob)
                found.append(entry["key"])
        except ChangeRefused:
            continue
    return tuple(dict.fromkeys(found))


def _fit(root: Path, change: ProgramChange) -> tuple[str, str] | None:
    try:
        check_base(root, change)
    except ChangeRefused as error:
        return error.code, error.detail
    return None


def stored_review(store: ChangeStore, record: ChangeRecord) -> ChangeReview:
    change = store.package(record.package)
    data = (store.folder / "packages" / f"{record.package}.json").read_bytes()
    return ChangeReview(record, change, signers(data, store), _differences(store.root, change),
                        _fit(store.root, change))


def offered_review(store: ChangeStore, package: str) -> ChangeReview | None:
    """The offered file if it is already here and whole; None: it has to be loaded."""
    record = next((item for item in store.records() if item.package == package), None)
    if record is None:
        return None
    try:
        return stored_review(store, record)
    except ChangeRefused as error:
        if error.code in ("package_missing", "package_damaged"):
            return None
        raise


def received_review(store: ChangeStore, data: bytes, number: int, request_sha256: str) -> ChangeReview:
    """Keep a loaded file only if it answers the request that the person has opened."""
    change = store.verify(data)
    need((change.request_number, change.request_sha256) == (number, request_sha256), "change_for_another_request")
    record, _change = store.receive(data)
    return stored_review(store, record)


def received_changes(store: ChangeStore, applied: frozenset[str],
                     refused: dict[str, tuple[str, str]]) -> tuple[ReceivedChange, ...]:
    result = []
    for record in store.records():
        try:
            problem = _fit(store.root, store.package(record.package))
        except ChangeRefused as error:
            problem = error.code, error.detail
        refusal = refused.get(record.id)
        if refusal and refusal[0] in _ABOUT_FILES and problem is None:
            refusal = None
        result.append(ReceivedChange(record, record.id in applied, problem, refusal))
    return tuple(result)
