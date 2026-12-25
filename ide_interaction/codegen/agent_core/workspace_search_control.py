"""Transient local OpenHands search cancellation, separate from persisted SDK tools."""
from threading import Event, Lock

_LOCK = Lock()
_LEASES = {}


class SearchCancellationLease:
    def __init__(self, conversation, should_stop):
        self.conversation, self.callback = conversation, should_stop
        self.revoked = Event()
        with _LOCK:
            if id(conversation) in _LEASES:
                raise RuntimeError("Search cancellation lease already owned")
            _LEASES[id(conversation)] = self

    def cancelled(self):
        return self.revoked.is_set() or bool(self.callback and self.callback())

    def close(self):
        self.revoked.set()
        with _LOCK:
            if _LEASES.get(id(self.conversation)) is self:
                del _LEASES[id(self.conversation)]


def search_cancellation(conversation):
    with _LOCK:
        lease = _LEASES.get(id(conversation))
    if lease is not None and lease.conversation is conversation:
        return lease.cancelled  # Remains revoked even if its registry entry is removed.
    def sdk_cancelled():
        state = getattr(conversation, "state", None)
        status = getattr(state, "execution_status", None)
        return getattr(status, "value", status) in {"paused", "error"}
    return sdk_cancelled
