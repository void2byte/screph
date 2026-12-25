"""Bounded numeric depth import and atomic export."""

from __future__ import annotations

import hashlib
import json
import math
import os
import tempfile
import warnings
import zipfile
from pathlib import Path

import numpy as np
from numpy.lib import format as npy_format
from PIL import Image

from vision.model_artifacts import compute_file_sha256

from .core import DepthMap, _shape

_MAX_SOURCE_BYTES = 256 * 1024 * 1024
_NPZ_SCHEMA = "screph.depth-npz.v1"


def _bounded_file(path: str | Path) -> Path:
    source = Path(path).expanduser().resolve(strict=True)
    if not source.is_file() or source.stat().st_size > _MAX_SOURCE_BYTES:
        raise ValueError("Depth source is not a bounded regular file")
    return source


def _numeric_depth(values: np.ndarray, *, units: str, provenance: dict) -> DepthMap:
    if units not in ("m", "mm"):
        raise ValueError("Numeric depth units must be 'm' or 'mm'")
    if values.ndim != 2:
        raise ValueError("Numeric depth must be a single 2D channel")
    _shape(*values.shape)
    if values.dtype.kind not in "uif" or values.dtype.itemsize > 8:
        raise ValueError("Numeric depth must have a real integer or float dtype")
    scaled = np.asarray(values, dtype=np.float32)
    if units == "mm":
        scaled = scaled / np.float32(1000)
    valid = np.isfinite(scaled) & (scaled > 0)
    return DepthMap(scaled, valid, "metric_depth", "m", provenance)


def _npy_header(stream) -> tuple[tuple[int, ...], np.dtype]:
    version = npy_format.read_magic(stream)
    if version == (1, 0):
        shape, fortran_order, dtype = npy_format.read_array_header_1_0(stream, max_header_size=10_000)
    elif version == (2, 0):
        shape, fortran_order, dtype = npy_format.read_array_header_2_0(stream, max_header_size=10_000)
    else:
        raise ValueError("Unsupported numeric depth array header version")
    if fortran_order or dtype.hasobject or len(shape) > 2:
        raise ValueError("Unsupported numeric depth array layout")
    return shape, dtype


def _load_npz(source: Path, expected_shape: tuple[int, int] | None) -> DepthMap:
    with zipfile.ZipFile(source) as archive:
        names = archive.namelist()
        if len(names) != 3 or set(names) != {"values.npy", "valid_mask.npy", "metadata.npy"}:
            raise ValueError("Depth NPZ has unexpected members")
        if any(info.file_size > 80 * 1024 * 1024 or info.compress_size > _MAX_SOURCE_BYTES for info in archive.infolist()):
            raise ValueError("Depth NPZ member exceeds bounds")
        headers = {}
        for name in names:
            with archive.open(name) as stream:
                shape, dtype = _npy_header(stream)
                item_count = math.prod(shape)
                if item_count * dtype.itemsize != archive.getinfo(name).file_size - stream.tell():
                    raise ValueError("Depth NPZ array header and byte count disagree")
                headers[name] = (shape, dtype)
        value_shape, value_dtype = headers["values.npy"]
        mask_shape, mask_dtype = headers["valid_mask.npy"]
        metadata_shape, metadata_dtype = headers["metadata.npy"]
        if len(value_shape) != 2 or mask_shape != value_shape:
            raise ValueError("Depth NPZ array shapes differ")
        _shape(*value_shape)
        if expected_shape is not None and tuple(value_shape) != tuple(expected_shape):
            raise ValueError("Depth shape does not match the source image")
        if value_dtype != np.dtype("<f4") or mask_dtype != np.dtype("?"):
            raise ValueError("Depth NPZ array dtypes differ from the schema")
        if len(metadata_shape) != 1 or metadata_shape[0] > 65_536 or metadata_dtype != np.dtype("u1"):
            raise ValueError("Invalid depth NPZ metadata")
    with np.load(source, allow_pickle=False) as loaded:
        values = loaded["values"]
        mask = loaded["valid_mask"]
        metadata_bytes = loaded["metadata"]
    if metadata_bytes.dtype != np.uint8 or metadata_bytes.ndim != 1 or metadata_bytes.size > 65_536:
        raise ValueError("Invalid depth NPZ metadata")
    try:
        metadata = json.loads(metadata_bytes.tobytes())
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("Invalid depth NPZ metadata") from exc
    if not isinstance(metadata, dict) or metadata.get("schema") != _NPZ_SCHEMA:
        raise ValueError("Unsupported depth NPZ schema")
    if values.dtype != np.float32 or mask.dtype != np.bool_:
        raise ValueError("Depth NPZ array dtypes differ from the schema")
    if values.ndim != 2 or mask.shape != values.shape:
        raise ValueError("Depth NPZ array shapes differ")
    _shape(*values.shape)
    if expected_shape is not None and tuple(values.shape) != tuple(expected_shape):
        raise ValueError("Depth shape does not match the source image")
    if hashlib.sha256(values.astype("<f4", copy=False).tobytes()).hexdigest() != metadata.get("values_sha256"):
        raise ValueError("Depth NPZ values digest mismatch")
    if hashlib.sha256(mask.tobytes()).hexdigest() != metadata.get("valid_mask_sha256"):
        raise ValueError("Depth NPZ mask digest mismatch")
    provenance = dict(metadata.get("provenance") or {})
    provenance.update({"import_kind": "depth_npz", "source_sha256": compute_file_sha256(source), "sensor_verified": False})
    return DepthMap(values, mask, metadata.get("semantics"), metadata.get("units"), provenance)


def load_depth(path: str | Path, *, units: str = "m", expected_shape: tuple[int, int] | None = None) -> DepthMap:
    """Import metric NPY/uint16 PNG or TIFF, or a previously exported depth NPZ."""
    source = _bounded_file(path)
    suffix = source.suffix.lower()
    if expected_shape is not None:
        if not isinstance(expected_shape, tuple) or len(expected_shape) != 2:
            raise ValueError("expected_shape must be (height, width)")
        _shape(*expected_shape)
    if suffix == ".npz":
        return _load_npz(source, expected_shape)
    if units not in ("m", "mm"):
        raise ValueError("Numeric depth units must be 'm' or 'mm'")
    if suffix == ".npy":
        with source.open("rb") as handle:
            shape, dtype = _npy_header(handle)
            if len(shape) != 2:
                raise ValueError("Numeric depth must be a single 2D channel")
            _shape(*shape)
            if dtype.kind not in "uif" or dtype.itemsize > 8:
                raise ValueError("Numeric depth must have a real integer or float dtype")
            if math.prod(shape) * dtype.itemsize != source.stat().st_size - handle.tell():
                raise ValueError("Numeric depth header and byte count disagree")
            if expected_shape is not None and tuple(shape) != tuple(expected_shape):
                raise ValueError("Depth shape does not match the source image")
        values = np.load(source, allow_pickle=False, mmap_mode="r")
    elif suffix in (".png", ".tif", ".tiff"):
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(source) as image:
                _shape(image.height, image.width)
                if len(image.getbands()) != 1:
                    raise ValueError("Depth raster must have one channel")
                values = np.asarray(image)
        if values.dtype != np.uint16:
            raise ValueError("Depth raster must be uint16")
    else:
        raise ValueError("Unsupported depth file extension")
    if expected_shape is not None and tuple(values.shape) != tuple(expected_shape):
        raise ValueError("Depth shape does not match the source image")
    provenance = {
        "source": "imported_numeric",
        "source_format": suffix[1:],
        "source_sha256": compute_file_sha256(source),
        "input_units": units,
        "sensor_verified": False,
    }
    return _numeric_depth(values, units=units, provenance=provenance)


def export_depth(path: str | Path, depth: DepthMap) -> Path:
    """Atomically write depth and provenance as a pickle-free NPZ archive."""
    if not isinstance(depth, DepthMap):
        raise TypeError("depth must be a DepthMap")
    target = Path(path).expanduser().resolve()
    if target.suffix.lower() != ".npz":
        raise ValueError("Depth export requires a .npz destination")
    target.parent.mkdir(parents=True, exist_ok=True)
    values = np.ascontiguousarray(depth.values, dtype="<f4")
    mask = np.ascontiguousarray(depth.valid_mask, dtype=np.bool_)
    metadata = {
        "schema": _NPZ_SCHEMA,
        "semantics": depth.semantics,
        "units": depth.units,
        "provenance": depth.provenance,
        "values_sha256": hashlib.sha256(values.tobytes()).hexdigest(),
        "valid_mask_sha256": hashlib.sha256(mask.tobytes()).hexdigest(),
    }
    encoded = json.dumps(metadata, allow_nan=False, sort_keys=True).encode("utf-8")
    if len(encoded) > 65_536:
        raise ValueError("Depth export metadata is too large")
    with tempfile.NamedTemporaryFile(dir=target.parent, prefix=f".{target.name}.", suffix=".part", delete=False) as handle:
        pending = Path(handle.name)
    try:
        with pending.open("wb") as handle:
            np.savez_compressed(handle, values=values, valid_mask=mask, metadata=np.frombuffer(encoded, dtype=np.uint8))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(pending, target)
    finally:
        pending.unlink(missing_ok=True)
    return target
