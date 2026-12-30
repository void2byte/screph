"""Finite, volatile authority for exact tool previews; never reconstructed JSON."""
from collections import OrderedDict
from copy import deepcopy
from dataclasses import dataclass, replace
import json
from time import monotonic

from ..contracts import ActionRequest


def works_on_shown_frame(kind: str) -> bool:
    """Other actions name their frame or objects: what the person looks at does not concern them."""
    return kind.startswith(("cv.", "image_edit."))


def require_preview_gui_thread():
    from utils.qt_threading import is_qt_gui_thread
    if not is_qt_gui_thread():
        raise RuntimeError("agent.preview_gui_thread_required")


@dataclass(frozen=True)
class PendingToolPreview:
    request: ActionRequest
    token: str
    adapter_key: str
    owner: object
    turn_id: str
    task_id: str
    revisions: tuple
    images: tuple
    issued_at: float
    size_bytes: int

    def require_current(self, runtime, context):
        # Only the Sequence inspection projection may advance inside the turn.
        # Every other context field still belongs to the original UI invocation.
        def invocation(value):
            return replace(value, metadata={key: item for key, item in value.metadata.items()
                                           if key != "sequence_context"}) if value is not None else None
        if invocation(self.request.context) != invocation(context):
            raise ValueError("agent.preview_invocation_changed")
        adapters = runtime.action_router.adapters
        if adapters.get(self.adapter_key) is not self.owner:
            raise ValueError("agent.preview_owner_changed")
        from screen_selector.selector.application.element_commands import unchanged_canvas

        with unchanged_canvas():  # the owners of one Canvas check the same project
            for key, owner, revision in self.revisions:
                if adapters.get(key) is not owner:
                    raise ValueError("agent.preview_owner_changed")
                owner.require_turn_revision(revision)
                if key == "selector_commands" and works_on_shown_frame(self.request.kind):
                    owner.require_turn_frame(revision)
        if works_on_shown_frame(self.request.kind):
            for image in self.images:
                runtime.require_current_canvas_frame(image)


class PendingToolPreviews:
    MAX_ITEMS = 128
    MAX_ITEM_BYTES = 1_048_576
    MAX_TOTAL_BYTES = 4_194_304
    TTL_SECONDS = 900

    def __init__(self):
        self._items = OrderedDict()

    def register(self, request, *, token, adapter_key, owner, turn_id, task_id, revisions, images):
        if (not isinstance(request, ActionRequest) or request.context is None
                or not token or not turn_id or not task_id or owner is None
                or not request.request_id.startswith(turn_id + ":")):
            raise ValueError("agent.preview_authority_invalid")
        request = deepcopy(request)
        size = _request_size(request)
        if size > self.MAX_ITEM_BYTES:
            raise ValueError("agent.preview_authority_too_large")
        self._expire()
        if token in self._items:
            raise ValueError("agent.preview_authority_duplicate")
        self._items[token] = PendingToolPreview(request, token, adapter_key, owner, turn_id, task_id,
            tuple(revisions), tuple(images), monotonic(), size)
        self._trim()

    def accept_first_save(self, adapters, *, session_id, turn_id, task_id, path):
        """Only Selector can revalidate an element plan when its document gets a file."""
        self._expire()
        for token, pending in self._items.items():
            context = pending.request.context
            if (pending.turn_id != turn_id or pending.task_id != task_id or context.session_id != session_id
                    or context.project_path or pending.adapter_key != "selector_commands"
                    or adapters.get(pending.adapter_key) is not pending.owner or len(pending.revisions) != 1):
                continue
            key, owner, revision = pending.revisions[0]
            if key != pending.adapter_key or owner is not pending.owner:
                continue
            request = replace(pending.request, context=replace(context, project_path=path))
            size = _request_size(request)
            if size > self.MAX_ITEM_BYTES:
                continue
            try:
                updated = owner.preview_after_first_save(token, revision, path)
            except (ValueError, RuntimeError, LookupError):
                # The original invocation will fail the usual stale-context check.
                continue
            self._items[token] = replace(pending, request=request, revisions=((key, owner, updated),),
                                         size_bytes=size)
        self._trim()

    def _trim(self):
        while len(self._items) > self.MAX_ITEMS or sum(item.size_bytes for item in self._items.values()) > self.MAX_TOTAL_BYTES:
            self._release(self._items.popitem(last=False)[1])

    def take(self, token, request, *, turn_id, task_id):
        self._expire()
        pending = self._items.pop(token, None)
        if pending is None:
            return None
        try:
            matches = (pending.turn_id == turn_id and pending.task_id == task_id
                and pending.request.kind == request.kind and pending.request.request_id == request.request_id
                and _arguments(pending.request) == _arguments(request))
        except (TypeError, ValueError):
            matches = False
        if not matches:
            self._release(pending)
            raise ValueError("agent.preview_authority_mismatch")
        return pending

    def discard(self, *, token="", session_id=""):
        for key, pending in tuple(self._items.items()):
            if key == token or (session_id and pending.request.context.session_id == session_id):
                self._release(self._items.pop(key))

    def _expire(self):
        for key, pending in tuple(self._items.items()):
            if monotonic() - pending.issued_at >= self.TTL_SECONDS:
                self._release(self._items.pop(key))

    @staticmethod
    def _release(pending):
        discard = getattr(pending.owner, "discard_preview_token", None)
        if callable(discard):
            discard(pending.token)


def _request_size(request):
    return len(json.dumps({"input": dict(request.input_payload), "context": request.context.__dict__},
                          ensure_ascii=False, allow_nan=False).encode("utf-8"))


def _arguments(request):
    return json.dumps(dict(request.input_payload), sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False, allow_nan=False)
