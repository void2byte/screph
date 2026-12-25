"""A bounded request to an already paired Runtime peer. No launcher, discovery, retry or device."""

from runtime.transport import zenoh_link as link
from runtime.host_capture.protocol import MAX_BODY, CaptureError

from .protocol import LIMIT, require


def opening_reason(reason):
    if reason in ("zenoh_open", "unassigned", "disconnected", "zenoh_missing", "invalid_endpoint", "zenoh_start",
                  "lane_in_use"):
        return reason
    return "unavailable"


class AssignedChannel:
    def __init__(self, endpoint, *, response_limit=LIMIT):
        require(type(response_limit) is int and LIMIT <= response_limit <= MAX_BODY)
        self._limit = response_limit
        try:
            self._peer = link.Requester(*endpoint)
        except link.LinkError as error:
            # No request was sent. Keep the two distinct startup timeouts and the
            # link check separate without forwarding diagnostics from the TLS library.
            raise CaptureError("capture." + opening_reason(str(error))) from None

    def exchange(self, request, timeout, stop):
        try:
            require(4 <= len(request) <= LIMIT)
            return self._peer.exchange(request, timeout, stop, limit=self._limit)
        except link.LinkError as error:
            # Keep the bounded causes relevant to an already-bound request.
            reason = str(error) if str(error) in ("deadline", "cancelled") else "disconnected"
            raise CaptureError("capture." + reason) from None

    def close(self):
        self._peer.close()
