"""Apply the enabled changes at the very start of a process and notice a failed start.

``main.py`` calls :func:`activate` before its first project import; a separately started worker
module calls :func:`activate_worker` before its own ones. With no received change both only look
for one file. ``--without-changes`` starts the original program.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import logging
import os
from pathlib import Path
import secrets
import sys

logger = logging.getLogger(__name__)

SWITCH_OFF = "--without-changes"
# The set that the main process applied. Its workers take exactly the same one, even if the
# person has switched something since. Whoever sets the variable can only choose among packages
# whose signature is checked again.
PINNED = "SCREPH_PROGRAM_CHANGES"
_OFF = "off"
_WORKER_ARGUMENTS = ("--internal-", "--support-chat-helper", "--screph-x11-hotkeys-worker", "--codegen-python-lsp")
ROOT = Path(__file__).resolve().parents[2]


@dataclass(slots=True)
class Activation:
    """What this process runs with. The interface reads it; it never changes after the start."""

    applied: dict[str, object] = field(default_factory=dict)  # change id -> ProgramChange
    packages: tuple[str, ...] = ()
    refused: dict[str, tuple[str, str]] = field(default_factory=dict)  # change id -> code, detail
    turned_off: tuple[str, ...] = ()  # after a failed start
    switched_off: bool = False  # by the command line
    problem: str = ""

    def view_records(self) -> tuple[dict, ...]:
        return tuple(record for change in self.applied.values() for record in change.view)


_current: Activation | None = None
_start = None


def current() -> Activation:
    return _current or Activation()


def _config_dir(argv: list[str], environ) -> str | None:
    """main() reads --config-dir much later than the first project import."""
    for index, value in enumerate(argv[1:], 1):
        if value == "--config-dir" and index + 1 < len(argv):
            return argv[index + 1]
        if value.startswith("--config-dir="):
            return value.partition("=")[2]
    return environ.get("SCREPH_CONFIG_DIR")


def is_worker(argv: list[str]) -> bool:
    return len(argv) > 1 and argv[1].startswith(_WORKER_ARGUMENTS)


def activate(argv: list[str] | None = None, *, worker: bool | None = None, root: Path = ROOT, environ=None,
             trust=None) -> Activation:
    """Apply the changes of this copy. A problem never prevents the original program from starting."""
    global _current
    if _current is not None:
        return _current
    argv = sys.argv if argv is None else argv
    environ = os.environ if environ is None else environ
    worker = is_worker(argv) if worker is None else worker
    _current = Activation()
    if "__compiled__" in globals() or getattr(sys, "frozen", False):
        return _current
    pinned = environ.get(PINNED) if worker else None
    if not worker:
        environ[PINNED] = _OFF  # also when a change is switched on later, while this process runs
    if pinned == _OFF or SWITCH_OFF in argv:
        _current.switched_off = SWITCH_OFF in argv
        return _current
    try:
        from .places import changes_dir, copy_dir

        config = _config_dir(argv, environ)
        folder = copy_dir(root, changes_dir({**environ, "SCREPH_CONFIG_DIR": config} if config else environ))
        if (folder / "state.json").is_file():
            _apply(_current, folder, root, trust, worker, pinned.split(",") if pinned else None)
    except Exception as error:  # the original program must start whatever happened to the store
        logger.warning("Received changes are not applied: %s", error, exc_info=True)
        _current.problem = str(getattr(error, "code", "") or type(error).__name__)
    if not worker and _current.packages:
        environ[PINNED] = ",".join(_current.packages)
    return _current


def activate_worker() -> Activation:
    """First line of a module that is started as a separate process."""
    return activate(worker=True) if _current is None else _current


def _apply(result: Activation, folder: Path, root: Path, trust, worker: bool, pinned: list[str] | None) -> None:
    from .documents import ChangeRefused
    from .overlay import ChangedModules
    from .store import ChangeStore

    store = ChangeStore(root, folder=folder, trust=trust)
    if not worker:
        result.turned_off = _settle_failed_starts(store)
    finder, applied = ChangedModules(root), {}
    for record in store.records():
        if record.package not in pinned if pinned is not None else not record.enabled:
            continue
        try:
            change = store.package(record.package)
            if change.id != record.id:
                raise ChangeRefused("package_damaged")
            finder.add(change)
        except ChangeRefused as error:
            result.refused[record.id] = (error.code, error.detail)
            logger.warning("Change %s of request %s is not applied: %s", record.id, record.number, error)
            continue
        applied[record.package] = change
    if applied and not worker:
        try:
            _watch_start(store, list(applied))
        except (OSError, ChangeRefused) as error:
            # Nobody would notice that such a start has failed, so it runs the original program.
            refusal = getattr(error, "code", "storage_failed"), ""
            result.refused.update({change.id: refusal for change in applied.values()})
            raise
    finder.install()
    result.applied = {change.id: change for change in applied.values()}
    result.packages = tuple(applied)


# --- Failed starts ---------------------------------------------------------------------------------


class _Start:
    """A file that stays locked while the program starts. Unlocked and present: the start failed."""

    def __init__(self, store, packages: list[str]) -> None:
        self.store, self.packages = store, packages
        self.path = store.folder / "starts" / f"{secrets.token_hex(8)}.json"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._stream = self.path.open("x+b", buffering=0)
        try:
            self._stream.write(json.dumps(packages).encode("ascii"))
            _lock(self._stream)
        except OSError:
            self.finish()
            raise

    def finish(self) -> None:
        self._stream.close()
        self.path.unlink(missing_ok=True)


def _lock(stream) -> None:
    stream.seek(0)
    if sys.platform == "win32":
        import msvcrt

        msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl

        fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


def _settle_failed_starts(store) -> tuple[str, ...]:
    """Blame the starts that broke. Their files are deleted only after the decision is saved."""
    folder = store.folder / "starts"
    if not folder.is_dir():
        return ()
    with store.locked():
        failed = {}
        for path in folder.glob("*.json"):
            try:
                with path.open("r+b") as stream:
                    _lock(stream)
                    failed[path] = stream.read(1024 * 1024)
            except OSError:
                continue  # another process is still starting
        turned_off = store.settle_failed_starts([_packages(data) for data in failed.values()])
        for path in failed:
            path.unlink(missing_ok=True)
    return turned_off


def _packages(data: bytes) -> frozenset[str] | None:
    """None: a full disk or a power failure has cut the file short, so nobody knows what it named."""
    try:
        return frozenset(json.loads(data))
    except (ValueError, TypeError):
        return None


def _watch_start(store, packages: list[str]) -> None:
    """From here on a start that breaks turns off a change on its first run."""
    global _start
    with store.locked():
        _start = _Start(store, packages)


def finish_start(*, confirm: bool = True) -> None:
    """The window works, or the program has ended normally.

    Without ``confirm`` this process only stops being watched: it does other work than the
    program with its window, so its end says nothing about the changes.
    """
    global _start
    if _start is None:
        return
    start, _start = _start, None
    try:
        start.finish()
        if confirm:
            start.store.confirm_start(start.packages)
    except Exception:
        logger.warning("A successful start with received changes is not recorded", exc_info=True)
