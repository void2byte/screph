"""CV-owned, local preview storage; never a canonical CV result or Canvas store.

Unsaved previews belong to one leased session and are disposable after its
workers drain. Explicitly saved previews are immutable and survive restarts.
The caller must drain workers before close(); no source pixels are substituted
when a trial produces text or fails.
"""
from __future__ import annotations

from contextlib import contextmanager
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import re
import shutil
import threading
from uuid import uuid4

from PySide6.QtCore import QByteArray, QBuffer, QIODevice, QLockFile
from PySide6.QtGui import QImage, QImageReader

from screen_selector.cv.result_store.paths import get_cv_results_dir
from .result_codec import MAX_ASSETS, MAX_DOCUMENT_BYTES, MAX_RESULT_BYTES, decode_result, encode_result


class FrameTrialStoreError(ValueError):
    """Invalid, corrupt, unavailable, or over-budget trial preview storage."""


class FrameTrialStore:
    MAX_STORE_BYTES = 512 * 1024 * 1024
    MAX_RUN_BYTES = 128 * 1024 * 1024
    MAX_FRAME_BYTES = 16 * 1024 * 1024
    MAX_METADATA_BYTES = 1024 * 1024
    MAX_MANIFEST_BYTES = 8 * 1024 * 1024
    MAX_TEXT_BYTES = 1024 * 1024
    MAX_FRAMES = 10000
    MAX_FILES = 100000
    MAX_IMAGE_DIMENSION = 16384
    MAX_IMAGE_PIXELS = 32 * 1024 * 1024
    ROLE = "cv_frame_trial_previews"
    VERSION = 1
    _ID = re.compile(r"[0-9a-f]{32}\Z")
    _IMAGE_NAME = re.compile(r"frame_[0-9]+_[0-9a-f]{32}\.png\Z")
    _RESULT_NAME = re.compile(r"result_[0-9]+_[0-9a-f]{32}\.json\Z")
    _ASSET_NAME = re.compile(r"result_[0-9]+_[0-9a-f]{32}_[0-9a-f]{64}\.bin\Z")

    def __init__(self, root: Path | None = None):
        self.root = (Path(root) if root is not None else get_cv_results_dir() / "frame_trials").resolve()
        self._mutex = threading.RLock()
        self._closed = False
        self.root.mkdir(parents=True, exist_ok=True)
        self._temporary = self.root / "temporary"
        self._saved = self.root / "saved"
        for directory in (self._temporary, self._saved):
            if directory.is_symlink():
                raise FrameTrialStoreError("Trial directory cannot be a symlink")
            directory.mkdir(exist_ok=True)
        self._session = self._temporary / uuid4().hex
        with self._root_lock():
            self._clean_abandoned_sessions()
            self._session.mkdir()
            self._session_lock = self._lease(self._session / "session.lock")
            if not self._session_lock.tryLock(0):
                raise FrameTrialStoreError("Could not lock trial session")
            (self._session / "runs").mkdir()

    @staticmethod
    def _lease(path: Path) -> QLockFile:
        lock = QLockFile(str(path))
        # Dead process leases are stale; a slow live process is never stale by age.
        lock.setStaleLockTime(0)
        return lock

    @contextmanager
    def _root_lock(self):
        lock = self._lease(self.root / "storage.lock")
        if not lock.tryLock(5000):
            raise FrameTrialStoreError("Trial storage is busy")
        try:
            yield
        finally:
            lock.unlock()

    def _clean_abandoned_sessions(self):
        for directory in self._temporary.iterdir():
            if not self._ID.fullmatch(directory.name) or directory.is_symlink() or not directory.is_dir():
                continue
            lease = self._lease(directory / "session.lock")
            if not lease.tryLock(0):
                continue
            try:
                for child in directory.iterdir():
                    if child.name != "session.lock":
                        self._remove(child)
            finally:
                lease.unlock()
            directory.rmdir()

    @staticmethod
    def _remove(path: Path):
        if path.is_symlink() or path.is_file():
            path.unlink()
        elif path.exists():
            shutil.rmtree(path)

    def _ensure_open(self):
        if self._closed:
            raise FrameTrialStoreError("Trial store is closed")

    def _run_id(self, run_id: str):
        if not isinstance(run_id, str) or not self._ID.fullmatch(run_id):
            raise FrameTrialStoreError("Invalid trial run identity")

    def _run_directory(self, run_id: str) -> Path:
        self._run_id(run_id)
        for directory in (self._saved / run_id, self._session / "runs" / run_id):
            if directory.is_symlink():
                raise FrameTrialStoreError("Trial run cannot be a symlink")
            if directory.is_dir():
                return directory
        raise FrameTrialStoreError("Trial run does not exist")

    @staticmethod
    def _json_types(value, depth=0):
        if depth > 32:
            raise FrameTrialStoreError("Trial JSON nesting exceeds limit")
        if isinstance(value, dict):
            for key, item in value.items():
                if not isinstance(key, str):
                    raise FrameTrialStoreError("Trial JSON keys must be strings")
                FrameTrialStore._json_types(item, depth + 1)
        elif isinstance(value, list):
            for item in value:
                FrameTrialStore._json_types(item, depth + 1)
        elif value is not None and type(value) not in (str, int, float, bool):
            raise FrameTrialStoreError("Trial data must be plain JSON")

    def _json_bytes(self, value, limit: int) -> bytes:
        self._json_types(value)
        try:
            data = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
        except (ValueError, TypeError, RecursionError) as exc:
            raise FrameTrialStoreError("Invalid trial JSON") from exc
        if len(data) > limit:
            raise FrameTrialStoreError("Trial JSON exceeds byte limit")
        return data

    def _manifest_bytes(self, manifest: dict) -> bytes:
        data = self._json_bytes(manifest, self.MAX_MANIFEST_BYTES)
        return self._json_bytes({"payload": manifest, "sha256": sha256(data).hexdigest()}, self.MAX_MANIFEST_BYTES)

    def _disk_bytes(self, directory: Path) -> int:
        total = count = 0
        for current, directories, files in os.walk(directory, followlinks=False):
            for name in directories + files:
                if (Path(current) / name).is_symlink():
                    raise FrameTrialStoreError("Trial storage contains a symlink")
            for name in files:
                count += 1
                if count > self.MAX_FILES:
                    raise FrameTrialStoreError("Trial storage file count exceeds limit")
                total += (Path(current) / name).stat().st_size
        return total

    def _reserve(self, directory: Path, extra: int):
        if self._disk_bytes(directory) + extra > self.MAX_RUN_BYTES:
            raise FrameTrialStoreError("Trial run disk limit exceeded")
        if self._disk_bytes(self.root) + extra > self.MAX_STORE_BYTES:
            raise FrameTrialStoreError("Trial storage disk limit exceeded")

    @staticmethod
    def _atomic_write(path: Path, data: bytes):
        staging = path.with_name(path.name + "." + uuid4().hex + ".tmp")
        try:
            with staging.open("xb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            if staging.read_bytes() != data:
                raise FrameTrialStoreError("Trial write verification failed")
            os.replace(staging, path)
        finally:
            staging.unlink(missing_ok=True)

    def _load_manifest(self, directory: Path) -> dict:
        path = directory / "manifest.json"
        if path.is_symlink() or not path.is_file() or path.stat().st_size > self.MAX_MANIFEST_BYTES:
            raise FrameTrialStoreError("Missing or oversized trial manifest")
        try:
            envelope = json.loads(path.read_bytes())
            manifest = envelope["payload"]
            encoded = self._json_bytes(manifest, self.MAX_MANIFEST_BYTES)
            if sha256(encoded).hexdigest() != envelope["sha256"]:
                raise FrameTrialStoreError("Trial manifest digest mismatch")
            if manifest["role"] != self.ROLE or manifest["version"] != self.VERSION:
                raise FrameTrialStoreError("Unsupported trial manifest")
            self._run_id(manifest["run_id"])
            if manifest["run_id"] != directory.name or type(manifest["saved"]) is not bool:
                raise FrameTrialStoreError("Trial manifest identity mismatch")
            if manifest["saved"] != (directory.parent == self._saved):
                raise FrameTrialStoreError("Trial manifest retention mismatch")
            if not isinstance(manifest["metadata"], dict) or not isinstance(manifest["state"], str):
                raise FrameTrialStoreError("Invalid trial metadata or state")
            self._text(manifest["state"])
            if not manifest["state"] or (manifest["saved"] and manifest["state"] == "running"):
                raise FrameTrialStoreError("Invalid saved trial state")
            self._json_bytes(manifest["metadata"], self.MAX_METADATA_BYTES)
            frames = manifest["frames"]
            if not isinstance(frames, list) or len(frames) > self.MAX_FRAMES:
                raise FrameTrialStoreError("Trial frame count exceeds limit")
            previous = -1
            for frame in frames:
                index = frame["frame_index"]
                if type(index) is not int or index < 0 or index <= previous:
                    raise FrameTrialStoreError("Invalid trial frame order")
                previous = index
                for key in ("text", "status", "error"):
                    self._text(frame[key])
                if not isinstance(frame["source"], dict):
                    raise FrameTrialStoreError("Invalid trial source")
                self._json_bytes(frame["source"], self.MAX_METADATA_BYTES)
                elapsed = frame["elapsed_ms"]
                if type(elapsed) not in (int, float) or not math.isfinite(elapsed) or elapsed < 0:
                    raise FrameTrialStoreError("Invalid trial timing")
                if frame["image"] is not None:
                    artifact = frame["image"]
                    if not self._IMAGE_NAME.fullmatch(artifact["file"]):
                        raise FrameTrialStoreError("Invalid trial image reference")
                    if not re.fullmatch(r"[0-9a-f]{64}", artifact["sha256"]):
                        raise FrameTrialStoreError("Invalid trial image digest")
                    if type(artifact["bytes"]) is not int or not 0 < artifact["bytes"] <= self.MAX_FRAME_BYTES:
                        raise FrameTrialStoreError("Invalid trial image size")
                    self._dimensions(artifact["width"], artifact["height"])
                result = frame.get("result")
                if result is not None:
                    self._validate_file_descriptor(result, self._RESULT_NAME, MAX_DOCUMENT_BYTES)
                    if not isinstance(result["assets"], list) or len(result["assets"]) > MAX_ASSETS:
                        raise FrameTrialStoreError("Trial result asset count exceeds limit")
                    seen = set()
                    total = 0
                    for asset in result["assets"]:
                        self._validate_file_descriptor(asset, self._ASSET_NAME, MAX_RESULT_BYTES, allow_empty=True)
                        if asset["sha256"] in seen or asset["file"] in seen:
                            raise FrameTrialStoreError("Duplicate trial result asset")
                        seen.update((asset["sha256"], asset["file"]))
                        total += asset["bytes"]
                    if total > MAX_RESULT_BYTES:
                        raise FrameTrialStoreError("Trial result asset budget exceeded")
            return manifest
        except FrameTrialStoreError:
            raise
        except (KeyError, TypeError, ValueError, RecursionError, UnicodeError) as exc:
            raise FrameTrialStoreError("Corrupt trial manifest") from exc

    def _text(self, text: str):
        if not isinstance(text, str) or len(text.encode("utf-8")) > self.MAX_TEXT_BYTES:
            raise FrameTrialStoreError("Trial text exceeds byte limit or is invalid")

    def _dimensions(self, width: int, height: int):
        if type(width) is not int or type(height) is not int or not (0 < width <= self.MAX_IMAGE_DIMENSION and 0 < height <= self.MAX_IMAGE_DIMENSION) or width * height > self.MAX_IMAGE_PIXELS:
            raise FrameTrialStoreError("Trial preview dimensions exceed limit")

    def _decode(self, data: bytes, width: int, height: int) -> QImage:
        self._dimensions(width, height)
        buffer = QBuffer()
        buffer.setData(QByteArray(data))
        buffer.open(QIODevice.OpenModeFlag.ReadOnly)
        reader = QImageReader(buffer, b"PNG")
        size = reader.size()
        self._dimensions(size.width(), size.height())
        if (size.width(), size.height()) != (width, height):
            raise FrameTrialStoreError("Trial preview dimension mismatch")
        image = reader.read()
        if image.isNull() or (image.width(), image.height()) != (width, height):
            raise FrameTrialStoreError("Corrupt trial preview image")
        return image

    def _read_artifact(self, directory: Path, artifact: dict) -> QImage:
        path = directory / artifact["file"]
        if path.is_symlink() or not path.is_file() or path.stat().st_size != artifact["bytes"] or path.stat().st_size > self.MAX_FRAME_BYTES:
            raise FrameTrialStoreError("Missing or oversized trial image")
        data = path.read_bytes()
        if len(data) != artifact["bytes"] or sha256(data).hexdigest() != artifact["sha256"]:
            raise FrameTrialStoreError("Trial preview digest mismatch")
        return self._decode(data, artifact["width"], artifact["height"])

    @staticmethod
    def _validate_file_descriptor(artifact, pattern, limit, *, allow_empty=False):
        if not isinstance(artifact, dict) or not isinstance(artifact.get("file"), str) or not pattern.fullmatch(artifact["file"]):
            raise FrameTrialStoreError("Invalid trial result file reference")
        if not isinstance(artifact.get("sha256"), str) or not re.fullmatch(r"[0-9a-f]{64}", artifact["sha256"]):
            raise FrameTrialStoreError("Invalid trial result digest")
        if type(artifact.get("bytes")) is not int or not (0 if allow_empty else 1) <= artifact["bytes"] <= limit:
            raise FrameTrialStoreError("Invalid trial result file size")

    @staticmethod
    def _result_files(result):
        return [result, *result["assets"]] if result is not None else []

    def _read_result(self, directory, descriptor):
        def read(artifact):
            path = directory / artifact["file"]
            if path.is_symlink() or not path.is_file() or path.stat().st_size != artifact["bytes"]:
                raise FrameTrialStoreError("Missing or oversized trial result file")
            with path.open("rb") as stream:
                data = stream.read(artifact["bytes"] + 1)
            if len(data) != artifact["bytes"] or sha256(data).hexdigest() != artifact["sha256"]:
                raise FrameTrialStoreError("Trial result file digest mismatch")
            return data
        data = read(descriptor)
        assets = {asset["sha256"]: read(asset) for asset in descriptor["assets"]}
        try:
            return decode_result(data, assets)
        except (ValueError, TypeError, KeyError, RecursionError, UnicodeError) as exc:
            raise FrameTrialStoreError("Corrupt trial result snapshot") from exc

    def create_run(self, metadata: dict) -> str:
        with self._mutex, self._root_lock():
            self._ensure_open()
            if not isinstance(metadata, dict):
                raise FrameTrialStoreError("Trial metadata must be an object")
            snapshot = json.loads(self._json_bytes(metadata, self.MAX_METADATA_BYTES))
            run_id = uuid4().hex
            manifest = {"role": self.ROLE, "version": self.VERSION, "run_id": run_id, "metadata": snapshot, "state": "running", "saved": False, "frames": []}
            data = self._manifest_bytes(manifest)
            directory = self._session / "runs" / run_id
            self._reserve(directory, len(data))
            directory.mkdir()
            try:
                self._atomic_write(directory / "manifest.json", data)
            except Exception:
                self._remove(directory)
                raise
            return run_id

    def write_frame(self, run_id: str, frame_index: int, *, image: QImage | None, text: str = "", status: str = "completed", error: str = "", elapsed_ms: float = 0, source: dict | None = None, result=None) -> dict:
        with self._mutex, self._root_lock():
            self._ensure_open()
            directory = self._run_directory(run_id)
            manifest = self._load_manifest(directory)
            if manifest["saved"] or manifest["state"] != "running":
                raise FrameTrialStoreError("Trial run is no longer writable")
            if type(frame_index) is not int or frame_index < 0:
                raise FrameTrialStoreError("Invalid trial frame index")
            for value in (text, status, error):
                self._text(value)
            if type(elapsed_ms) not in (int, float) or not math.isfinite(elapsed_ms) or elapsed_ms < 0:
                raise FrameTrialStoreError("Invalid trial timing")
            if source is not None and not isinstance(source, dict):
                raise FrameTrialStoreError("Trial source must be an object")
            entry = {"frame_index": frame_index, "text": text, "status": status, "error": error, "elapsed_ms": elapsed_ms, "source": json.loads(self._json_bytes(source or {}, self.MAX_METADATA_BYTES)), "image": None, "result": None}
            result_files = {}
            if result is not None:
                document, assets = encode_result(result)
                prefix = f"result_{frame_index}_{uuid4().hex}"
                name = prefix + ".json"
                descriptor = {"file": name, "sha256": sha256(document).hexdigest(), "bytes": len(document), "assets": []}
                result_files[name] = document
                for digest, content in assets.items():
                    asset_name = prefix + "_" + digest + ".bin"
                    descriptor["assets"].append({"file": asset_name, "sha256": digest, "bytes": len(content)})
                    result_files[asset_name] = content
                # Verify semantic decoding before any trial manifest can publish it.
                decode_result(document, assets)
                entry["result"] = descriptor
            pixels = None
            if image is not None:
                if not isinstance(image, QImage) or image.isNull():
                    raise FrameTrialStoreError("Invalid trial preview image")
                self._dimensions(image.width(), image.height())
                buffer = QBuffer()
                buffer.open(QIODevice.OpenModeFlag.WriteOnly)
                if not image.save(buffer, "PNG"):
                    raise FrameTrialStoreError("Could not encode trial preview")
                pixels = bytes(buffer.data())
                if len(pixels) > self.MAX_FRAME_BYTES:
                    raise FrameTrialStoreError("Trial image exceeds byte limit")
                self._decode(pixels, image.width(), image.height())
                entry["image"] = {"file": f"frame_{frame_index}_{uuid4().hex}.png", "sha256": sha256(pixels).hexdigest(), "bytes": len(pixels), "width": image.width(), "height": image.height()}
            previous = next((frame for frame in manifest["frames"] if frame["frame_index"] == frame_index), None)
            manifest["frames"] = sorted([frame for frame in manifest["frames"] if frame["frame_index"] != frame_index] + [entry], key=lambda frame: frame["frame_index"])
            if len(manifest["frames"]) > self.MAX_FRAMES:
                raise FrameTrialStoreError("Trial frame count exceeds limit")
            data = self._manifest_bytes(manifest)
            self._reserve(directory, len(data) + len(pixels or b"") + sum(map(len, result_files.values())))
            artifact_path = directory / entry["image"]["file"] if pixels is not None else None
            try:
                for name, content in result_files.items():
                    self._atomic_write(directory / name, content)
                if entry["result"] is not None:
                    self._read_result(directory, entry["result"])
                if artifact_path is not None:
                    self._atomic_write(artifact_path, pixels)
                    self._read_artifact(directory, entry["image"])
                self._atomic_write(directory / "manifest.json", data)
            except Exception:
                if artifact_path is not None:
                    artifact_path.unlink(missing_ok=True)
                for name in result_files:
                    (directory / name).unlink(missing_ok=True)
                raise
            if previous is not None and previous["image"] is not None:
                (directory / previous["image"]["file"]).unlink(missing_ok=True)
            for artifact in self._result_files(previous.get("result") if previous is not None else None):
                (directory / artifact["file"]).unlink(missing_ok=True)
            return json.loads(self._json_bytes(entry, self.MAX_MANIFEST_BYTES))

    def finish_run(self, run_id: str, status: str) -> dict:
        with self._mutex, self._root_lock():
            self._ensure_open()
            self._text(status)
            if not status or status == "running":
                raise FrameTrialStoreError("Trial run needs a terminal state")
            directory = self._run_directory(run_id)
            manifest = self._load_manifest(directory)
            if manifest["saved"]:
                raise FrameTrialStoreError("Saved trial previews are immutable")
            manifest["state"] = status
            data = self._manifest_bytes(manifest)
            self._reserve(directory, len(data))
            self._atomic_write(directory / "manifest.json", data)
            return manifest

    def inspect_run(self, run_id: str) -> dict:
        """Read integrity/schema-validated metadata, without validating PNG bytes.

        This is a bounded manifest projection for progress and saved-run lists.
        Use read_run() for full artifact validation or read_image() for the
        selected preview; this projection does not promise valid image bytes.
        """
        with self._mutex:
            self._ensure_open()
            return self._load_manifest(self._run_directory(run_id))

    def read_run(self, run_id: str) -> dict:
        with self._mutex:
            self._ensure_open()
            directory = self._run_directory(run_id)
            manifest = self._load_manifest(directory)
            for frame in manifest["frames"]:
                if frame["image"] is not None:
                    self._read_artifact(directory, frame["image"])
                if frame.get("result") is not None:
                    self._read_result(directory, frame["result"])
            return manifest

    def read_result(self, run_id: str, frame_index: int):
        """Decode only the selected detached CVFrame/trace, retaining no cache."""
        with self._mutex:
            self._ensure_open()
            if type(frame_index) is not int or frame_index < 0:
                raise FrameTrialStoreError("Invalid trial frame index")
            directory = self._run_directory(run_id)
            manifest = self._load_manifest(directory)
            frame = next((frame for frame in manifest["frames"] if frame["frame_index"] == frame_index), None)
            if frame is None:
                raise FrameTrialStoreError("Trial frame does not exist")
            return self._read_result(directory, frame["result"]) if frame.get("result") is not None else None

    def read_image(self, run_id: str, frame_index: int) -> QImage | None:
        with self._mutex:
            self._ensure_open()
            if type(frame_index) is not int or frame_index < 0:
                raise FrameTrialStoreError("Invalid trial frame index")
            directory = self._run_directory(run_id)
            manifest = self._load_manifest(directory)
            frame = next((frame for frame in manifest["frames"] if frame["frame_index"] == frame_index), None)
            if frame is None:
                raise FrameTrialStoreError("Trial frame does not exist")
            return self._read_artifact(directory, frame["image"]) if frame["image"] is not None else None

    def save_run(self, run_id: str) -> str:
        with self._mutex, self._root_lock():
            self._ensure_open()
            directory = self._run_directory(run_id)
            manifest = self.read_run(run_id)
            if manifest["saved"]:
                return run_id
            if manifest["state"] == "running":
                raise FrameTrialStoreError("Finish trial run before saving previews")
            staging = self._session / ("save_" + uuid4().hex)
            manifest["saved"] = True
            data = self._manifest_bytes(manifest)
            artifacts = [artifact for frame in manifest["frames"] for artifact in
                         ([frame["image"]] if frame["image"] is not None else []) + self._result_files(frame.get("result"))]
            artifact_bytes = sum(artifact["bytes"] for artifact in artifacts)
            self._reserve(staging, artifact_bytes + len(data))
            staging.mkdir()
            try:
                for artifact in artifacts:
                    name = artifact["file"]
                    shutil.copyfile(directory / name, staging / name)
                    with (staging / name).open("r+b") as stream:
                        stream.flush()
                        os.fsync(stream.fileno())
                for frame in manifest["frames"]:
                    if frame["image"] is not None:
                        self._read_artifact(staging, frame["image"])
                    if frame.get("result") is not None:
                        self._read_result(staging, frame["result"])
                # All artifact bytes have been verified before manifest publication.
                self._atomic_write(staging / "manifest.json", data)
                staging.rename(self._saved / run_id)
            finally:
                self._remove(staging)
            return run_id

    def list_saved(self) -> list[dict]:
        with self._mutex:
            self._ensure_open()
            return [self.inspect_run(directory.name) for directory in sorted(self._saved.iterdir()) if self._ID.fullmatch(directory.name) and directory.is_dir()]

    def clear_run(self, run_id: str):
        with self._mutex, self._root_lock():
            self._ensure_open()
            self._run_id(run_id)
            self._remove(self._session / "runs" / run_id)

    def close(self):
        """Remove this session only. Caller must first drain its trial workers."""
        with self._mutex, self._root_lock():
            if self._closed:
                return
            for child in self._session.iterdir():
                if child.name != "session.lock":
                    self._remove(child)
            self._session_lock.unlock()
            self._session.rmdir()
            self._closed = True
