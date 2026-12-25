"""Changes and requests of one copy of the program. Standard library only, no Qt.

Every copy (a checkout or an unpacked archive) has its own folder outside its files, so an
update of the copy cannot delete it and a change made for one copy never reaches another.
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
import json
import logging
import os
from pathlib import Path
import secrets
from time import monotonic, sleep
from typing import Iterator

from .documents import (CLOCK_SKEW, HEX64, MAX_REQUEST_BYTES, MAX_SIGNED_BYTES, ChangeRefused, ProgramChange,
                        RequestDocument, digest, need, new_request, read_json, read_request, time_text, utc_now)
from .places import copy_dir
from .signatures import Trust, open_change, program_trust

logger = logging.getLogger(__name__)

STATE_SCHEMA = "screph.change-state.v1"
LOCAL_REQUEST_SCHEMA = "screph.local-request.v1"
MAX_STATE_BYTES = 1024 * 1024
OFF_PERSON, OFF_WITHDRAWN, OFF_START_FAILED, OFF_REPLACED = "person", "withdrawn", "start_failed", "replaced"
_RECORD_FIELDS = {"package", "number", "request_sha256", "revision", "title", "enabled", "confirmed",
                  "off_reason", "received_at"}


@dataclass(frozen=True, slots=True)
class ChangeRecord:
    """Local state of one received change."""

    id: str
    package: str
    number: int
    request_sha256: str
    revision: int
    title: str
    enabled: bool
    confirmed: bool  # the program has started with it at least once
    off_reason: str
    received_at: str


def _write(path: Path, data: bytes) -> None:
    from utils.file_publication import publish_staged_file

    path.parent.mkdir(parents=True, exist_ok=True)
    staging = path.with_name(f".{path.name}.{secrets.token_hex(8)}.tmp")
    try:
        with staging.open("xb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        publish_staged_file(staging, path, overwrite=True)
    finally:
        staging.unlink(missing_ok=True)


def _dump(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=False, indent=1, sort_keys=True).encode("utf-8")


def _read(path: Path, limit: int) -> bytes:
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    need(len(data) <= limit, "document_too_large", path.name)
    return data


class ChangeStore:
    """Receives, lists and switches the changes of one copy of the program."""

    def __init__(self, root: Path, *, folder: Path | None = None, trust: Trust | None = None) -> None:
        self.root = Path(root)
        self.folder = folder or copy_dir(self.root)
        self._trust = trust

    # --- Files --------------------------------------------------------------------------------

    @property
    def state_path(self) -> Path:
        return self.folder / "state.json"

    @property
    def trust(self) -> Trust:
        if self._trust is None:
            self._trust = program_trust()
        return self._trust

    @contextmanager
    def locked(self, timeout: float = 5.0) -> Iterator[None]:
        from runtime.filesystem.locking import exclusive_file_lock

        deadline = monotonic() + timeout
        while True:
            lock = exclusive_file_lock(self.folder / "state.lock")
            try:
                lock.__enter__()
                break
            except (PermissionError, BlockingIOError):
                if monotonic() >= deadline:
                    raise ChangeRefused("state_busy") from None
                sleep(0.05)
        try:
            yield
        finally:
            lock.__exit__(None, None, None)

    def _state(self) -> dict:
        try:
            data = _read(self.state_path, MAX_STATE_BYTES)
        except FileNotFoundError:
            return {"schema": STATE_SCHEMA, "copy": str(self.root), "failures": 0, "changes": {}, "revisions": {}}
        state = read_json(data, MAX_STATE_BYTES)
        need(isinstance(state, dict) and set(state) == {"schema", "copy", "failures", "changes", "revisions"}
             and state["schema"] == STATE_SCHEMA and type(state["failures"]) is int
             and isinstance(state["changes"], dict) and isinstance(state["revisions"], dict)
             and all(isinstance(item, dict) and set(item) == _RECORD_FIELDS
                     and isinstance(item["package"], str) and HEX64.fullmatch(item["package"])
                     for item in state["changes"].values()), "state_invalid")
        return state

    def _save(self, state: dict) -> None:
        _write(self.state_path, _dump(state))

    def installation(self) -> str:
        """Random identity of this copy. The developer signs a change for exactly this value."""
        path = self.folder / "installation"
        try:
            value = _read(path, 64).decode("ascii", "replace")
        except FileNotFoundError:
            with self.locked():
                if not path.exists():
                    _write(path, secrets.token_hex(32).encode("ascii"))
                value = _read(path, 64).decode("ascii", "replace")
        need(HEX64.fullmatch(value), "installation_invalid")
        return value

    # --- Requests -----------------------------------------------------------------------------

    def create_request(self, *, kind: str, text: str, program: dict, origin: str,
                       context_sha256: str | None = None) -> RequestDocument:
        """Remember the request before it is sent: only a remembered one can bring a change back."""
        document = new_request(installation=self.installation(), kind=kind, text=text, program=program,
                               context_sha256=context_sha256)
        self._save_request(document, origin, None)
        return document

    def _request_path(self, sha256: str) -> Path:
        need(isinstance(sha256, str) and HEX64.fullmatch(sha256), "request_unknown")
        return self.folder / "requests" / f"{sha256}.json"

    def _save_request(self, document: RequestDocument, origin: str, number: int | None) -> None:
        _write(self._request_path(document.sha256), _dump({
            "schema": LOCAL_REQUEST_SCHEMA, "document": document.raw.decode("utf-8"), "origin": origin,
            "number": number}))

    def request(self, sha256: str) -> tuple[RequestDocument, str, int | None]:
        """Return the document, the server origin it went to and its number, if it was accepted."""
        path = self._request_path(sha256)
        try:
            item = read_json(_read(path, 4 * MAX_REQUEST_BYTES), 4 * MAX_REQUEST_BYTES)
        except FileNotFoundError:
            raise ChangeRefused("request_unknown") from None
        need(isinstance(item, dict) and set(item) == {"schema", "document", "origin", "number"}
             and item["schema"] == LOCAL_REQUEST_SCHEMA and isinstance(item["document"], str)
             and isinstance(item["origin"], str) and (item["number"] is None or type(item["number"]) is int),
             "request_unknown")
        document = read_request(item["document"].encode("utf-8"))
        need(document.sha256 == sha256, "request_unknown")
        return document, item["origin"], item["number"]

    def request_accepted(self, sha256: str, number: int) -> None:
        document, origin, known = self.request(sha256)
        need(type(number) is int and number > 0 and known in (None, number), "request_number_changed")
        if known is None:
            self._save_request(document, origin, number)

    def forget_request(self, sha256: str) -> None:
        """Drop a request that the server never accepted."""
        _document, _origin, number = self.request(sha256)
        need(number is None, "request_already_accepted")
        self._request_path(sha256).unlink(missing_ok=True)

    # --- Changes ------------------------------------------------------------------------------

    def _package_path(self, package: str) -> Path:
        need(isinstance(package, str) and HEX64.fullmatch(package), "package_unknown")
        return self.folder / "packages" / f"{package}.json"

    def verify(self, data: bytes) -> ProgramChange:
        """Check who signed the change and whether it answers a request made in this copy."""
        change = open_change(data, self.trust)
        need(change.installation == self.installation(), "change_for_another_copy")
        document, _origin, number = self.request(change.request_sha256)
        need(document.installation == change.installation and number in (None, change.request_number),
             "change_for_another_request")
        need(change.base["execution"] == "source", "change_for_another_program")
        return change

    def package(self, package: str) -> ProgramChange:
        """Read a stored change again. Its name and its signature are checked every time."""
        try:
            data = _read(self._package_path(package), MAX_SIGNED_BYTES)
        except FileNotFoundError:
            raise ChangeRefused("package_missing") from None
        except OSError:  # another program, for example an antivirus, holds the file
            raise ChangeRefused("package_unreadable") from None
        need(digest(data) == package, "package_damaged")
        return self.verify(data)

    def receive(self, data: bytes, *, now: datetime | None = None) -> tuple[ChangeRecord, ProgramChange]:
        """Store an offered change, switched off. Turning it on is a separate act of the person."""
        change, now = self.verify(data), now or utc_now()
        need(change.issued_at <= now + CLOCK_SKEW, "change_from_future")
        package = digest(data)
        with self.locked():
            state = self._state()
            known = state["changes"].get(change.id)
            if known is None or known["package"] != package:
                need(now < change.expires_at, "change_offer_expired")
                highest = state["revisions"].get(change.request_sha256, 0)
                need(change.revision > highest and change.revision >= self._newest_stored(change.request_sha256),
                     "change_older_than_known")
                need(known is None, "change_id_reused")
                _write(self._package_path(package), data)
                state["changes"][change.id] = {
                    "package": package, "number": change.request_number, "request_sha256": change.request_sha256,
                    "revision": change.revision, "title": change.title, "enabled": False, "confirmed": False,
                    "off_reason": "", "received_at": time_text(now)}
                state["revisions"][change.request_sha256] = change.revision
                self._save(state)
            else:
                self._restore(package, data)
        return self.record(change.id), change

    def _newest_stored(self, request_sha256: str) -> int:
        """The files of the changes remember what a list that was set aside has forgotten."""
        newest = 0
        for path in (self.folder / "packages").glob("*.json"):
            try:
                change = self.package(path.stem)
            except ChangeRefused:
                continue
            if change.request_sha256 == request_sha256:
                newest = max(newest, change.revision)
        return newest

    def _restore(self, package: str, data: bytes) -> None:
        """Loading a change again repairs its lost or damaged file."""
        path = self._package_path(package)
        try:
            intact = digest(_read(path, MAX_SIGNED_BYTES)) == package
        except (ChangeRefused, OSError):
            intact = False
        if not intact:
            _write(path, data)

    def records(self) -> tuple[ChangeRecord, ...]:
        changes = self._state()["changes"]
        return tuple(ChangeRecord(id=key, **value) for key, value in
                     sorted(changes.items(), key=lambda item: (item[1]["received_at"], item[0])))

    def record(self, change_id: str) -> ChangeRecord:
        for item in self.records():
            if item.id == change_id:
                return item
        raise ChangeRefused("change_unknown")

    def enable(self, change_id: str) -> ChangeRecord:
        """Turn the change on from the next start; the changes that it replaces are turned off."""
        from .overlay import check_base

        change = self.package(self.record(change_id).package)
        with self.locked():
            state = self._state()
            record = state["changes"].get(change_id)
            need(record is not None, "change_unknown")
            need(record["off_reason"] != OFF_WITHDRAWN, "change_withdrawn")
            replaced = set(change.supersedes) | {
                key for key, item in state["changes"].items()
                if key != change_id and item["request_sha256"] == change.request_sha256}
            need(record["revision"] == state["revisions"].get(change.request_sha256), "change_older_than_known")
            parts = _exclusive_parts(change)
            for key, item in state["changes"].items():
                if key == change_id or key in replaced or not item["enabled"]:
                    continue
                try:
                    other = self.package(item["package"])
                except ChangeRefused:
                    continue  # a start refuses it as well, so it replaces nothing
                need(not parts & _exclusive_parts(other), "change_overlaps", str(item["number"]))
            check_base(self.root, change)
            for key in replaced & set(state["changes"]):
                state["changes"][key].update(enabled=False, off_reason=OFF_REPLACED)
            record.update(enabled=True, off_reason="", confirmed=False)
            state["failures"] = 0
            self._save(state)
        return self.record(change_id)

    def disable(self, change_id: str, reason: str = OFF_PERSON) -> ChangeRecord:
        """Return the original code from the next start. Works even if the package is damaged."""
        with self.locked():
            state = self._state()
            record = state["changes"].get(change_id)
            need(record is not None, "change_unknown")
            if record["off_reason"] != OFF_WITHDRAWN:
                record.update(enabled=False, off_reason=reason)
                self._save(state)
        return self.record(change_id)

    def reset(self) -> None:
        """Set a damaged state aside and continue without changes. Packages stay on disk."""
        with self.locked():
            if self.state_path.exists():
                os.replace(self.state_path, self.folder / f"state.broken-{secrets.token_hex(4)}.json")

    # --- Starts of the program ------------------------------------------------------------------

    def settle_failed_starts(self, failed: list[frozenset[str] | None]) -> tuple[str, ...]:
        """Turn off what the program could not start with. Return the ids that were turned off.

        A change on its first run is turned off after one failed start. Changes that worked
        before are suspected only after two failures in a row. ``None`` is a start whose packages
        are not known: every enabled change is suspected. The caller holds :meth:`locked`.
        """
        if not failed:
            return ()
        state = self._state()
        state["failures"] += len(failed)
        off = []
        for key, item in state["changes"].items():
            if item["enabled"] and any(packages is None or item["package"] in packages for packages in failed) and (
                    not item["confirmed"] or state["failures"] >= 2):
                item.update(enabled=False, off_reason=OFF_START_FAILED)
                off.append(key)
        if off:
            state["failures"] = 0
        self._save(state)
        return tuple(off)

    def confirm_start(self, packages: list[str]) -> None:
        with self.locked():
            state = self._state()
            for item in state["changes"].values():
                if item["package"] in packages:
                    item["confirmed"] = True
            state["failures"] = 0
            self._save(state)


def _exclusive_parts(change: ProgramChange) -> set[str]:
    """What only one enabled change may bring: a module, or an extension with this name."""
    return {item.path for item in change.modules} | (
        {f"extension:{change.extension.id}"} if change.extension is not None else set())


def tree_revision(root: Path) -> str | None:
    """Commit of a git copy, or the identity of the unpacked archive. Runs no program."""
    root = Path(root)
    try:
        git = root / ".git"
        if git.is_file():
            git = (root / git.read_text("utf-8").partition("gitdir:")[2].strip()).resolve()
        if git.is_dir():
            head = (git / "HEAD").read_text("utf-8").strip()
            if not head.startswith("ref:"):
                return head[:40] or None
            name = head.partition(":")[2].strip()
            common = git / "commondir"
            folders = [git] + ([(git / common.read_text("utf-8").strip()).resolve()] if common.is_file() else [])
            for folder in folders:
                if (folder / name).is_file():
                    return (folder / name).read_text("utf-8").strip()[:40] or None
            for folder in folders:
                packed = folder / "packed-refs"
                for line in packed.read_text("utf-8").splitlines() if packed.is_file() else ():
                    if line.endswith(" " + name):
                        return line.split(" ", 1)[0][:40]
            return None
        snapshot = root / "OPEN_SOURCE_SNAPSHOT.json"
        if snapshot.is_file():
            return "snapshot-" + digest(snapshot.read_bytes())[:24]
    except (OSError, UnicodeDecodeError):
        logger.debug("The revision of this copy is not readable", exc_info=True)
    return None
