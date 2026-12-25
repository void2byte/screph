"""Fence one connection until the device and its ledger are closed. No application plan."""

from contextlib import closing, contextmanager
import sqlite3

from .attempts import Admission, AttemptJournal, refused
from .ledger import _acquire
from .protocol import Refused, digest, require
from .window_resource import WindowEndpoint


class ResourceReservation:
    """One-use opening for an assigned endpoint. A new lease has a new run ID."""

    pending_exit = None

    def __init__(self, directory, admission: Admission):
        self.admission = admission
        self.directory = directory
        self.journal = AttemptJournal(directory, admission.binding)

    @classmethod
    def for_endpoint(cls, directory, endpoint: WindowEndpoint, run: str):
        require(type(endpoint) is WindowEndpoint, "window.invalid_resource")
        rights = tuple(digest(op) for op in endpoint.operations)
        return cls(directory, Admission(1, "", run, endpoint.release, None, endpoint.assigned.identity, rights))

    @contextmanager
    def _fence(self):
        try:
            self.journal.root.mkdir(parents=True, exist_ok=True)
            path = self.journal.path.with_suffix(".owner")
            require(path.resolve() == path, "resume.invalid_storage")
            lock = _acquire(path)
        except (sqlite3.Error, OSError, TypeError, KeyError, ValueError):
            raise Refused("resume.owner_unverified") from None
        with closing(lock):
            yield

    def reserve(self, stack):
        stack.enter_context(self._fence())
        self._check_previous(self.journal.entries())
        self.journal.append(self.admission, "reserved")

    def _check_previous(self, entries):
        require(not entries, "resume.already_claimed")

    def required_boundary(self, ledger):
        return None

    def busy(self):
        # Called exclusively on rejection by Ledger.__init__, before opening the source or device.
        self.journal.append(self.admission, "resolved", refused(self.admission, "execution.resource_busy"))

    def started(self, grant):
        self.journal.append(self.admission, "started", grant)

    def closed(self, grant):
        self.journal.append(self.admission, "closed", grant)
