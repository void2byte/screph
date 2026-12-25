"""One launch owner's directory. No enrollment on open and no state under a checkout."""

from __future__ import annotations

import argparse
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path, PureWindowsPath
import sqlite3
from uuid import uuid4

from .placement import PlacementError, _name


def owner_directory():
    """Independent of application settings, SCREPH_CONFIG_DIR, installation and report paths."""
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA", ""))
        path = base / "Screph" / "ScrephData" / "runtime"
    else:
        base = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local" / "state"))
        path = base / "screph" / "runtime"
    if not base.is_absolute():
        raise PlacementError("placement.owner_unavailable")
    return path.resolve()


def _component(value):
    name = _name(value)
    if name.endswith(".") or PureWindowsPath(name).is_reserved():
        raise PlacementError("placement.invalid_name")
    return name


def _path(base, *parts):
    directory = base.joinpath(*parts)
    if directory.resolve() != directory:
        raise PlacementError("placement.aliased_workspace")
    return directory


@contextmanager
def _registry(*, enroll=False):
    path = _path(owner_directory(), "clients.sqlite3")
    try:
        if enroll:
            path.parent.mkdir(parents=True, exist_ok=True)
        elif not path.is_file():
            raise PlacementError("placement.client_not_registered")
        mode = "rwc" if enroll else "ro"
        with closing(sqlite3.connect(path.as_uri() + "?mode=" + mode, uri=True, timeout=2)) as db, db:
            db.execute("BEGIN IMMEDIATE" if enroll else "BEGIN")
            if enroll:
                db.execute("CREATE TABLE IF NOT EXISTS clients (id TEXT PRIMARY KEY, node TEXT NOT NULL UNIQUE)")
                db.execute("CREATE TABLE IF NOT EXISTS names (name TEXT PRIMARY KEY COLLATE NOCASE,"
                           " client_id TEXT NOT NULL REFERENCES clients(id))")
            yield db
    except (OSError, sqlite3.Error):
        raise PlacementError("placement.owner_unavailable") from None


@dataclass(frozen=True, slots=True)
class Client:
    """One stable identity for a canonical node and its explicitly approved aliases."""

    id: str
    node: str
    aliases: tuple[str, ...]

    @classmethod
    def _read(cls, db, name):
        row = db.execute("SELECT id, node FROM names JOIN clients ON client_id=id WHERE name=?", (name,)).fetchone()
        if row is None:
            return None
        client_id, node = row
        if not isinstance(client_id, str) or len(client_id) != 32 or any(c not in "0123456789abcdef" for c in client_id):
            raise PlacementError("placement.owner_unavailable")
        names = tuple(_component(n) for n, in db.execute(
            "SELECT name FROM names WHERE client_id=? ORDER BY name", (client_id,)))
        if node not in names:
            raise PlacementError("placement.owner_unavailable")
        return cls(client_id, node, tuple(n for n in names if n != node))

    @classmethod
    def resolve(cls, name):
        name = _component(name)
        with _registry() as db:
            client = cls._read(db, name)
            if client is None:
                raise PlacementError("placement.client_not_registered")
            return client

    @classmethod
    def enroll(cls, node, aliases=()):
        """Owner action. Repeating enrollment can add names, never move them to another client."""
        names = tuple(_component(n) for n in (node, *aliases))
        with _registry(enroll=True) as db:
            client = cls._read(db, node)
            if client and client.node != node:
                raise PlacementError("placement.client_conflict")
            client_id = client.id if client else uuid4().hex
            if not client:
                db.execute("INSERT INTO clients VALUES (?,?)", (client_id, node))
            for name in names:
                row = db.execute("SELECT client_id FROM names WHERE name=?", (name,)).fetchone()
                if not row:
                    db.execute("INSERT INTO names VALUES (?,?)", (name, client_id))
                elif row[0] != client_id:
                    raise PlacementError("placement.client_conflict")
            return cls._read(db, node)

    def hold_for_launch(self, hold_lock):
        """Wait only for an active kit switch. A second application still fails immediately."""
        from runtime.filesystem.locking import exclusive_file_lock

        directory = self.directory
        with exclusive_file_lock(directory / "runtime-switch.lock", wait=True):
            return hold_lock(directory)

    def check_mapping(self, entries):
        """One canonical installation. An alias cannot select a second route."""
        aliases = {n.lower() for n in (self.node, *self.aliases)}
        if any(n != self.node and isinstance(n, str) and n.lower() in aliases for n in entries):
            raise PlacementError("placement.client_conflict")

    @property
    def directory(self):
        return _path(owner_directory(), "clients", self.id)


def program_directory(program):
    """The program may also require one launch across all its assigned clients."""
    return _path(owner_directory(), "programs", _component(program))


@dataclass(frozen=True, slots=True)
class SourceWorkspace:
    """State follows the client ID. A report destination never selects a different owner."""

    home: Path
    runs: Path

    @classmethod
    def reserve(cls, client, *, program, run_root, hold_lock):
        """Keep all handles, including partial acquisitions, in the launcher's enclosing scope."""
        if not isinstance(client, Client) or Client.resolve(client.node) != client:
            raise PlacementError("placement.client_changed")
        directory = client.directory
        home = _path(directory, _component(program))
        runs = _path(Path(run_root).resolve(), client.node)
        owner = owner_directory()
        if runs.is_relative_to(owner) or owner.is_relative_to(runs):
            raise PlacementError("placement.aliased_workspace")
        if not client.hold_for_launch(hold_lock) or not hold_lock(runs):
            raise PlacementError("source_busy")
        home.mkdir(parents=True, exist_ok=True)
        return cls(home, runs)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    operations = parser.add_subparsers(dest="action", required=True)
    enroll = operations.add_parser("enroll", allow_abbrev=False)
    enroll.add_argument("--node", required=True)
    enroll.add_argument("--alias", action="append", default=[])
    operations.add_parser("resolve", allow_abbrev=False).add_argument("--name", required=True)
    args = parser.parse_args(argv)
    try:
        result = Client.enroll(args.node, args.alias) if args.action == "enroll" else Client.resolve(args.name)
    except PlacementError as error:
        print(json.dumps(dict(ok=False, reason=error.code)))
        return 3
    print(json.dumps(dict(ok=True, client=asdict(result))))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
