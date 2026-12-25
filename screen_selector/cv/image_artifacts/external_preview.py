"""Standalone files for explicitly opening logical images in external viewers."""

from pathlib import Path
from tempfile import TemporaryDirectory

from .reader import is_image_view
from .writer import materialize_png

_preview_directory: TemporaryDirectory | None = None


def external_image_path(path: str | Path) -> Path:
    global _preview_directory
    source = Path(path)
    if not is_image_view(source):
        return source
    if _preview_directory is None:
        _preview_directory = TemporaryDirectory(prefix="screph-image-previews-")
    exported = materialize_png(source, _preview_directory.name)
    # This directory is created and owned only by this preview service.
    # Preserve the requested image; old external previews are disposable.
    from project_core.storage import ArtifactStore

    store = ArtifactStore(Path(_preview_directory.name).absolute())
    files = sorted(
        store.root_dir.glob("*.png"), key=lambda p: p.stat().st_mtime_ns, reverse=True
    )
    retained_bytes = exported.stat().st_size
    retained_count = 1
    for candidate in files:
        if candidate == exported:
            continue
        size = candidate.stat().st_size
        if retained_count >= 32 or retained_bytes + size > 128 * 1024 * 1024:
            store.resolve_ref(candidate.name).unlink()
        else:
            retained_bytes += size
            retained_count += 1
    return exported
