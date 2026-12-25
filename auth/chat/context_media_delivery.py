"""One manifest and exact approved PNG bytes, with no file paths in IPC or HTTP."""

from feedback.media_contract import MediaDescriptor
from feedback.media_store import MediaBlobStore
from feedback.media_submission import validate_media_wire
from ui_common.context_picker.contracts import canonical_bytes
from screph_process.messages import translate

from .context_delivery import NOT_SENT, current_thread, post_submission


def submit_media_context(client, auth_context, wire, *, media_store=None):
    from .api import SupportChatApiError

    try:
        validate_media_wire(wire)
        support = current_thread(client, auth_context).get("context_media_support")
        if support is None:
            raise ValueError("Media capability missing")
        validate_media_wire(wire, support)
        store = media_store or MediaBlobStore()
        files = [("manifest", (None, canonical_bytes(wire), "application/json"))]
        for value in wire["media"]:
            descriptor = MediaDescriptor.from_dict(value)
            files.append((descriptor.id, (descriptor.id + ".png", store.read(descriptor), "image/png")))
    except (OSError, ValueError, TypeError) as exc:
        raise SupportChatApiError(translate(
            "AccountMessages",
            "Не удалось проверить одобренные изображения, сервер или получателя.",
        ),
                                  code=NOT_SENT) from exc
    return post_submission(client, auth_context, "context-media-submissions", wire, files=files)
