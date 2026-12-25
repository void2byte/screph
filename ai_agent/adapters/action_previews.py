"""Bounded, one-use proposals shared by application-facing adapters."""
from collections import OrderedDict
from copy import deepcopy
import json
import uuid


class ActionPreviews:
    def __init__(self):
        self._pending = OrderedDict()

    @staticmethod
    def _identity(request):
        arguments = json.dumps(dict(request.input_payload), ensure_ascii=False,
                               allow_nan=False, sort_keys=True, separators=(",", ":"))
        return deepcopy((request.kind, arguments, request.context, request.request_id))

    def prepare(self, request):
        token = uuid.uuid4().hex
        self._pending[token] = self._identity(request)
        while len(self._pending) > 64:
            self._pending.popitem(last=False)
        return token

    def consume(self, request):
        identity = self._pending.pop(request.preview_token, None)
        if identity is None or identity != self._identity(request):
            raise ValueError("agent.preview_missing_or_changed")

    def discard(self, token):
        self._pending.pop(token, None)
