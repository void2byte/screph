"""Bounded reuse of pinned directories within one store operation."""

from contextlib import ExitStack, nullcontext
from threading import get_ident

from .locking import AdvisoryFileLock
from .safe_fs import PinnedDirectory


class PinnedStoreBatch:
    """Keep topology stable; each artifact retains its own lock and read-back."""

    def __init__(self, store):
        self.store = store
        self.owner_thread = get_ident()
        self.stack = ExitStack()
        self.directories = {}
        self.coordination = None

    def require_owner(self):
        if get_ident() != self.owner_thread:
            raise RuntimeError("A pinned store batch belongs to its creating thread")

    def __enter__(self):
        self.require_owner()
        if self.store._batch is not None:
            raise RuntimeError("Nested pinned store batches are not supported")
        try:
            self.coordination = self.stack.enter_context(self.store._coordination_directory())
            self.stack.enter_context(AdvisoryFileLock(
                self.coordination.child_path("topology.lock"), timeout_seconds=10.0,
                pinned_parent=self.coordination,
            ))
            self.store._assert_root_identity()
            self.store._batch = self
            return self
        except BaseException:
            self.stack.close()
            raise

    def directory(self, parts, *, create):
        self.require_owner()
        if parts not in self.directories:
            self.directories[parts] = self.stack.enter_context(
                PinnedDirectory(self.store.root_dir, parts, create=create)
            )
        else:
            self.directories[parts].assert_casefold_unambiguous()
        return nullcontext(self.directories[parts])

    def __exit__(self, exc_type, exc, tb):
        self.require_owner()
        try:
            self.store._assert_root_identity()
            for directory in self.directories.values():
                directory.assert_unchanged()
        finally:
            self.store._batch = None
            self.stack.close()
