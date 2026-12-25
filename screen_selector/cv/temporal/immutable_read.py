"""Revocable read authority over an exact set of committed temporal runs."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from concurrent.futures import CancelledError
from contextlib import contextmanager
from dataclasses import dataclass, fields, is_dataclass, replace
from threading import Event

from screen_selector.cv.result_store.temporal_retention import temporal_store_lock

from .contracts import TemporalProjectBinding


_OWNER_KEY = object()


class ImmutableTemporalReadAuthority:
    """Ephemeral capability issued by a verified artifact owner, never JSON."""

    __slots__ = ("_validate_current", "_validate_run", "_run_ids")

    def __init__(self, key, *, run_ids, validate_current, validate_run):
        if key is not _OWNER_KEY:
            raise TypeError("Immutable read authority must be issued by an artifact owner.")
        self._run_ids = tuple(run_ids)
        if len(self._run_ids) != 2 or len(set(self._run_ids)) != 2:
            raise ValueError("An experiment read authority requires two exact runs.")
        self._validate_current = validate_current
        self._validate_run = validate_run

    def assert_current(self, binding: TemporalProjectBinding | None = None) -> None:
        self._validate_current(binding)

    def validate(self, query, run_id, binding):
        self.assert_current(binding)
        self.require_member(run_id)
        self._validate_run(query, run_id)
        self.assert_current(binding)

    def require_member(self, run_id):
        if run_id not in self._run_ids:
            raise LookupError("Run is outside the immutable experiment read authority.")


def _issue_immutable_read_authority(*, run_ids, validate_current, validate_run):
    """Internal issuer seam used only by the verified project artifact owner."""
    return ImmutableTemporalReadAuthority(_OWNER_KEY, run_ids=run_ids,
        validate_current=validate_current, validate_run=validate_run)


@dataclass(frozen=True, slots=True, init=False)
class ImmutableTemporalFileReadSource:
    """Owner-issued file-only request data; contains no GUI callback or owner."""

    root: str
    run_ids: tuple[str, str]

    def __init__(self, key, *, root, run_ids):
        if key is not _OWNER_KEY:
            raise TypeError("A file read source must be issued by a verified owner.")
        object.__setattr__(self, "root", str(root))
        object.__setattr__(self, "run_ids", tuple(run_ids))

    def require_member(self, run_id):
        if run_id not in self.run_ids:
            raise LookupError("Run is outside the immutable experiment read authority.")


class _ImmutableQuerySurface:
    """Finite metadata/viewport API, without listing, replay, apply or Run."""
    def get_run(self, run_id):
        return self._read("get_run", run_id)

    def get_run_input_snapshot(self, run_id):
        return self._read("get_run_input_snapshot", run_id)

    def get_run_config(self, run_id):
        return self._read("get_run_config", run_id)

    def get_run_provenance(self, run_id):
        return self._read("get_run_provenance", run_id)

    def validate_terminal_commit(self, run_id, **kwargs):
        return self._read("validate_terminal_commit", run_id, **kwargs)

    def query_output_channel_page(self, run_id, **kwargs):
        return self._read("query_output_channel_page", run_id, **kwargs)

    def project_to_timeline(self, run_id, **kwargs):
        return self._read("project_to_timeline", run_id, **kwargs)


def _copy_read_value(value):
    """Copy finite query DTOs, including their mapping-proxy payloads."""
    if is_dataclass(value) and not isinstance(value, type):
        return replace(value, **{
            item.name: _copy_read_value(getattr(value, item.name))
            for item in fields(value) if item.init
        })
    if isinstance(value, Mapping):
        return {key: _copy_read_value(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return tuple(_copy_read_value(item) for item in value)
    if isinstance(value, list):
        return [_copy_read_value(item) for item in value]
    return value


class _OperationReads(_ImmutableQuerySurface):
    """Disposable snapshots for one exact A/B read; never retained by the UI."""

    def __init__(self, query, authority, cancel_event):
        self._query = query
        self._authority = authority
        self._values = {}
        self._active = True
        self._cancel_event = cancel_event

    def _read(self, method, run_id, **kwargs):
        if not self._active:
            raise LookupError("Immutable experiment read operation is closed.")
        if self._cancel_event.is_set():
            raise CancelledError("Immutable experiment reading was cancelled.")
        self._authority.require_member(run_id)
        key = (method, run_id, tuple(sorted(kwargs.items())))
        if key not in self._values:
            if len(self._values) >= 128:
                raise ValueError("Immutable experiment read exceeds its query budget.")
            self._values[key] = getattr(self._query, method)(run_id, **kwargs)
        return _copy_read_value(self._values[key])

    def verify_readback(self, fresh):
        for (method, run_id, arguments), expected in self._values.items():
            actual = fresh._read(method, run_id, **dict(arguments))
            if actual != expected:
                raise ValueError("Immutable experiment dependencies changed during reading.")

    def close(self):
        self._active = False
        self._values.clear()


class ImmutableTemporalRunQuery(_ImmutableQuerySurface):
    """A bounded read surface; no unscoped listing, replay or mutation APIs."""

    def __init__(self, query, current_binding: Callable[[], TemporalProjectBinding], authority):
        if type(authority) is not ImmutableTemporalReadAuthority:
            raise TypeError("A verified immutable read authority is required.")
        authority.assert_current(current_binding())
        self._query = query
        self._current_binding = current_binding
        self._authority = authority

    def _read(self, method, run_id, **kwargs):
        self._authority.validate(self._query, run_id, self._current_binding())
        result = getattr(self._query, method)(run_id, **kwargs)
        self._authority.assert_current(self._current_binding())
        return result

    @contextmanager
    def operation(self):
        """Verify both refs before and after one coherent bounded projection.

        The existing store lock excludes retention/owner mutations. Read-back
        also detects external file changes, including a viewport observation
        outside the selected frame. No snapshot or authority escapes as a new
        store; callers may publish their DTO only after this context exits.
        """
        source = self.prepare_file_read()
        with immutable_file_read_operation(source, self._authority._validate_run,
                query=self._query) as reads:
            yield reads
        self._authority.assert_current(self._current_binding())

    def prepare_file_read(self):
        """Called by the GUI owner; only immutable file data crosses threads."""
        self._authority.assert_current(self._current_binding())
        return ImmutableTemporalFileReadSource(_OWNER_KEY, root=self._query.root,
            run_ids=self._authority._run_ids)


@contextmanager
def immutable_file_read_operation(source, validate_run, *, cancel_event=None, query=None):
    """File-only bounded operation; caller validates the live owner on return.

    ``validate_run`` is the pure artifact validator composed inside the file
    reader, not a callback carried by the request or a current-project owner.
    """
    if type(source) is not ImmutableTemporalFileReadSource:
        raise TypeError("An owner-issued immutable file read source is required.")
    if query is None:
        from screen_selector.cv.result_store.temporal_store import TemporalRunQueryService

        query = TemporalRunQueryService(source.root)
    cancelled = cancel_event if cancel_event is not None else Event()
    lock = temporal_store_lock(source.root)
    while not lock.acquire(timeout=0.05):
        if cancelled.is_set():
            raise CancelledError("Immutable experiment reading was cancelled.")
    reads = _OperationReads(query, source, cancelled)
    fresh = _OperationReads(query, source, cancelled)
    try:
        for run_id in source.run_ids:
            validate_run(reads, run_id)
        yield reads
        reads.verify_readback(fresh)
        for run_id in source.run_ids:
            validate_run(fresh, run_id)
        if cancelled.is_set():
            raise CancelledError("Immutable experiment reading was cancelled.")
    finally:
        reads.close()
        fresh.close()
        lock.release()
