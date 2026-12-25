"""One entry in the person's own Claude Code settings: ``mcpServers.screph``.

Claude Code keeps its MCP servers in the file which also holds its account and
history. So nothing read here leaves this module except the entry named screph:
no result, error or log line carries other content, and no copy of the file stays.
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, replace
import json
import os
from pathlib import Path
import stat
import time
from uuid import uuid4


SERVER_NAME = "screph"
ATTEMPTS = 5
# Claude Code locks the file with a directory beside it, refreshes the directory's
# time while it works and takes over one whose time stands still for this long.
LOCK_STALE_SECONDS = 10
LOCK_WAIT_SECONDS = 15


@dataclass(frozen=True)
class SettingsOutcome:
    """What became of the entry, or why the file is left as it was.

    ``written``, ``same``, ``removed`` and ``absent`` need nothing more. With
    ``differs`` the person decides about ``found``, the entry in the file. The
    file itself was unusable: ``missing``, ``link``, ``unreadable``, ``busy``
    (someone else keeps changing or locking it) and ``denied``.

    ``projects`` counts the projects with an entry of the same name: in their
    folders Claude Code takes that one instead of the entry this module changes.
    """

    status: str
    found: object = None
    projects: int = 0


class _Unusable(Exception):
    """Carries a status only: the text of the original error could quote the file."""


def settings_path(environ=os.environ, home: Path | None = None) -> Path:
    """The file which Claude Code reads its own servers from; it prefers an old one if that exists."""
    configured = environ.get("CLAUDE_CONFIG_DIR", "")
    home = home or Path.home()
    old = Path(configured or home / ".claude") / ".config.json"
    return old if old.is_file() else Path(configured or home) / ".claude.json"


def same_entry(found, entry: dict) -> bool:
    """Whether Claude Code would start the same server; it may add the default fields itself."""
    return isinstance(found, dict) and {
        key: value for key, value in found.items() if (key, value) not in (("type", "stdio"), ("env", {}))} == entry


def own_entry(found) -> bool:
    """Written by some installation of Screph, with whatever Python, and not extended by hand."""
    arguments = found.get("args") if isinstance(found, dict) else None
    return (isinstance(arguments, list) and len(arguments) == 4 and all(isinstance(item, str) for item in arguments)
            and arguments[0].replace("\\", "/").endswith("/ai_agent/external/client.py")
            and (arguments[1], arguments[3]) == ("--data-dir", "--stdio")
            and same_entry(found, {"command": found.get("command"), "args": arguments}))


def entry_text(entry) -> str:
    """The entry as the file holds it. Values of variables and headers can be keys, so they are not shown."""
    if isinstance(entry, dict):
        entry = {key: dict.fromkeys(value, "…") if key in ("env", "headers") and isinstance(value, dict) else value
                 for key, value in entry.items()}
    return f'"{SERVER_NAME}": ' + json.dumps(entry, ensure_ascii=False, indent=2)


def find_entry(path: Path, entry: dict) -> SettingsOutcome:
    """Compare without a change: ``same``, ``differs`` or ``absent``."""
    return _change(path, lambda found: _compare(found, entry), None, lambda: None)


def write_entry(path: Path, entry: dict, *, replacing=None, checkpoint=lambda: None) -> SettingsOutcome:
    """A different entry is replaced only when it is still ``replacing``, the one the person has seen."""
    def decide(found):
        outcome = _compare(found, entry)
        approved = outcome.status == "absent" or outcome.status == "differs" and found == replacing
        return SettingsOutcome("written") if approved else outcome
    return _change(path, decide, entry, checkpoint)


def remove_entry(path: Path, *, approved=None, checkpoint=lambda: None) -> SettingsOutcome:
    """An entry which Screph does not write is removed only when it is still ``approved``."""
    def decide(found):
        if found is None:
            return SettingsOutcome("absent")
        return SettingsOutcome("removed") if own_entry(found) or found == approved else SettingsOutcome("differs", found)
    return _change(path, decide, None, checkpoint)


def _compare(found, entry: dict) -> SettingsOutcome:
    if found is None:
        return SettingsOutcome("absent")
    return SettingsOutcome("same") if same_entry(found, entry) else SettingsOutcome("differs", found)


def _change(path: Path, decide, entry: dict | None, checkpoint) -> SettingsOutcome:
    try:
        for _attempt in range(ATTEMPTS):
            raw, settings = _read(path)
            outcome = replace(decide(settings.get("mcpServers", {}).get(SERVER_NAME)),
                              projects=_projects_with_entry(settings))
            if outcome.status not in ("written", "removed"):
                return outcome
            if _replace(path, raw, _with_entry(settings, entry), checkpoint):
                return outcome
        return SettingsOutcome("busy")
    except _Unusable as reason:
        return SettingsOutcome(str(reason))
    except OSError:
        return SettingsOutcome("denied")


def _projects_with_entry(settings: dict) -> int:
    projects = settings.get("projects")
    servers = (project.get("mcpServers") for project in (projects.values() if isinstance(projects, dict) else ())
               if isinstance(project, dict))
    return sum(isinstance(item, dict) and SERVER_NAME in item for item in servers)


def _read(path: Path) -> tuple[bytes, dict]:
    if path.is_symlink():
        raise _Unusable("link")
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        raise _Unusable("missing") from None
    try:
        settings = json.loads(raw.decode("utf-8"))
    except (ValueError, RecursionError):
        raise _Unusable("unreadable") from None
    if not isinstance(settings, dict) or not isinstance(settings.get("mcpServers", {}), dict):
        raise _Unusable("unreadable")
    return raw, settings


def _with_entry(settings: dict, entry: dict | None) -> bytes:
    """The text which Claude Code itself would write, checked to differ by this entry alone."""
    servers = dict(settings.get("mcpServers", {}))
    if entry is None:
        del servers[SERVER_NAME]
    else:
        servers[SERVER_NAME] = entry
    wanted = {**settings, "mcpServers": servers}
    try:
        # backslashreplace: half of a surrogate pair is legal in JSON and has no other form in UTF-8.
        content = json.dumps(wanted, ensure_ascii=False, indent=2, allow_nan=False).encode("utf-8", "backslashreplace")
        if json.loads(content.decode("utf-8")) == wanted:
            return content
    except (ValueError, RecursionError):
        pass
    raise _Unusable("unreadable")


def _replace(path: Path, raw: bytes, content: bytes, checkpoint) -> bool:
    """Put the new file in place whole; False when the file is no longer the one which was read."""
    temporary = path.with_name(f"{path.name}.{uuid4().hex}.screph")
    # Not tempfile: where Windows refuses a new file, it takes the refusal for a used name and tries on for ever.
    os.close(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
    try:
        _copy_access(path, temporary)
        with _locked(path, checkpoint):
            # Not before the wait: a program killed during it must not leave the account in a second file.
            with temporary.open("wb") as stream:
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
            for pause in (0.05, 0.1, 0.2, 0.4, 0.8):
                if path.is_symlink() or path.read_bytes() != raw:
                    return False
                checkpoint()
                try:
                    os.replace(temporary, path)
                    return True
                except PermissionError:  # Windows: some process has the file open at this moment
                    time.sleep(pause)
        raise _Unusable("denied")
    finally:
        temporary.unlink(missing_ok=True)


def _copy_access(source: Path, target: Path) -> None:
    """Before any content: the new file must not be readable to more people than the old one."""
    if os.name != "nt":
        os.chmod(target, stat.S_IMODE(source.stat().st_mode))
        return
    import win32security as security

    kind, part = security.SE_FILE_OBJECT, security.DACL_SECURITY_INFORMATION
    try:
        descriptor = security.GetNamedSecurityInfo(str(source), kind, part)
        own = descriptor.GetSecurityDescriptorControl()[0] & security.SE_DACL_PROTECTED
        part |= (security.PROTECTED_DACL_SECURITY_INFORMATION if own
                 else security.UNPROTECTED_DACL_SECURITY_INFORMATION)
        security.SetNamedSecurityInfo(str(target), kind, part, None, None, descriptor.GetSecurityDescriptorDacl(), None)
    except security.error:
        raise _Unusable("denied") from None


@contextmanager
def _locked(path: Path, checkpoint):
    lock = path.with_name(path.name + ".lock")
    deadline = time.monotonic() + LOCK_WAIT_SECONDS
    while True:
        checkpoint()
        try:
            lock.mkdir()
            break
        except (FileExistsError, PermissionError):  # Windows refuses a name which is just being deleted
            try:
                if time.time() - lock.stat().st_mtime > LOCK_STALE_SECONDS:
                    lock.rmdir()
                    continue
            except FileNotFoundError:
                pass
        if time.monotonic() >= deadline:
            raise _Unusable("busy")
        time.sleep(0.1)
    ours = lock.stat().st_mtime_ns
    try:
        yield
    finally:
        try:
            if lock.stat().st_mtime_ns == ours:  # otherwise it was held for too long and has a new owner
                lock.rmdir()
        except OSError:
            pass
