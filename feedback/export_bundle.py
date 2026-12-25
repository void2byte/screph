"""Explicit export of the exact reviewed context and owned approved images."""

from io import BytesIO
from zipfile import ZIP_STORED, ZipFile

from ui_common.context_picker.contracts import canonical_bytes

from .media_store import MediaBlobStore
from .store import _atomic_write


def export_bundle(context, media, path):
    from pathlib import Path

    # Read and verify each immutable owned blob once before publishing anything.
    store = MediaBlobStore()
    blobs = {item.sha256: store.read(item) for item in media}
    manifest = {"schema": "feedback-export.v1", "context": context.to_dict(),
                "media": [item.to_dict() for item in media]}
    output = BytesIO()
    with ZipFile(output, "w", compression=ZIP_STORED, allowZip64=False) as bundle:
        bundle.writestr("context.json", canonical_bytes(manifest))
        for digest, data in blobs.items():
            bundle.writestr(f"media/{digest}.png", data)
    _atomic_write(Path(path), output.getvalue())
