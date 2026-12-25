"""Contain manifest-relative model files in their selected storage root."""

from pathlib import Path, PurePosixPath, PureWindowsPath


def contained_model_path(root: Path, relative_path: str) -> Path:
    relative = str(relative_path).replace("\\", "/")
    windows = PureWindowsPath(relative)
    parts = relative.split("/")
    if (
        not relative
        or PurePosixPath(relative).is_absolute()
        or windows.drive
        or any(part in {"", ".", ".."} for part in parts)
        or any(":" in part for part in parts)
    ):
        raise ValueError(f"Unsafe model asset relative path: {relative_path!r}")
    base = root.expanduser().resolve()
    candidate = base.joinpath(*parts)
    if not candidate.resolve().is_relative_to(base):
        raise ValueError(f"Model asset path escapes storage: {relative_path!r}")
    return candidate
