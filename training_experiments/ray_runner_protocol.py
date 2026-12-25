"""Serializable invocation contract between Screph and the Ray job driver."""

from __future__ import annotations

import base64
from dataclasses import dataclass
import hashlib
from typing import Mapping

from project_core import canonical_json_bytes, parse_canonical_json_bytes

RAY_RUNNER_REQUEST_FORMAT = "screph.ray-classification-runner-request.v1"


@dataclass(frozen=True, slots=True)
class RayClassificationRunnerRequest:
    bundle_id: str
    bundle_path: str
    result_path: str
    execution_root: str
    storage_path: str
    submission_id: str
    num_workers: int
    use_gpu: bool

    def __post_init__(self) -> None:
        for field_name in (
            "bundle_id",
            "bundle_path",
            "result_path",
            "execution_root",
            "storage_path",
            "submission_id",
        ):
            value = getattr(self, field_name)
            if type(value) is not str or not value or "\n" in value or "\r" in value:
                raise ValueError(f"{field_name} is required")
        if type(self.num_workers) is not int or not 1 <= self.num_workers <= 64:
            raise ValueError("num_workers must be in 1..64")
        if type(self.use_gpu) is not bool:
            raise ValueError("use_gpu must be bool")

    def to_document(self) -> dict[str, object]:
        return {
            "format": RAY_RUNNER_REQUEST_FORMAT,
            "bundle_id": self.bundle_id,
            "bundle_path": self.bundle_path,
            "result_path": self.result_path,
            "execution_root": self.execution_root,
            "storage_path": self.storage_path,
            "submission_id": self.submission_id,
            "num_workers": self.num_workers,
            "use_gpu": self.use_gpu,
        }

    @classmethod
    def from_document(
        cls, document: Mapping[str, object]
    ) -> "RayClassificationRunnerRequest":
        expected = {
            "format",
            "bundle_id",
            "bundle_path",
            "result_path",
            "execution_root",
            "storage_path",
            "submission_id",
            "num_workers",
            "use_gpu",
        }
        if set(document) != expected or document.get("format") != (
            RAY_RUNNER_REQUEST_FORMAT
        ):
            raise ValueError("Ray runner request fields differ")
        use_gpu = document["use_gpu"]
        if type(use_gpu) is not bool:
            raise ValueError("Ray runner use_gpu must be bool")
        return cls(
            bundle_id=_required_str(document["bundle_id"], "bundle_id"),
            bundle_path=_required_str(document["bundle_path"], "bundle_path"),
            result_path=_required_str(document["result_path"], "result_path"),
            execution_root=_required_str(document["execution_root"], "execution_root"),
            storage_path=_required_str(document["storage_path"], "storage_path"),
            submission_id=_required_str(document["submission_id"], "submission_id"),
            num_workers=_required_int(document["num_workers"], "num_workers"),
            use_gpu=use_gpu,
        )


def encode_ray_runner_request(request: RayClassificationRunnerRequest) -> str:
    encoded = base64.urlsafe_b64encode(canonical_json_bytes(request.to_document()))
    return encoded.rstrip(b"=").decode("ascii")


def decode_ray_runner_request(value: str) -> RayClassificationRunnerRequest:
    token = str(value)
    if (
        not token
        or len(token) > 64 * 1024
        or any(
            character
            not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-"
            for character in token
        )
    ):
        raise ValueError("Ray runner request token is invalid")
    padding = "=" * (-len(token) % 4)
    try:
        payload = base64.urlsafe_b64decode((token + padding).encode("ascii"))
    except (ValueError, UnicodeError) as error:
        raise ValueError("Ray runner request token is invalid") from error
    document = parse_canonical_json_bytes(payload, max_bytes=48 * 1024)
    if not isinstance(document, Mapping):
        raise ValueError("Ray runner request must be an object")
    return RayClassificationRunnerRequest.from_document(document)


def ray_submission_id(bundle_id: str) -> str:
    digest = hashlib.sha256(str(bundle_id).encode("utf-8")).hexdigest()
    return f"screph_{digest}"


def _required_int(value: object, field_name: str) -> int:
    if type(value) is not int:
        raise ValueError(f"Ray runner {field_name} must be int")
    return value


def _required_str(value: object, field_name: str) -> str:
    if type(value) is not str:
        raise ValueError(f"Ray runner {field_name} must be str")
    return value


__all__ = [
    "RAY_RUNNER_REQUEST_FORMAT",
    "RayClassificationRunnerRequest",
    "decode_ray_runner_request",
    "encode_ray_runner_request",
    "ray_submission_id",
]
