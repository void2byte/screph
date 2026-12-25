"""Fail-closed path checks for experimental Screph Code mailbox handoffs."""

from __future__ import annotations

import hashlib
import os
import re
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Iterable, Mapping


_RESOURCE_URI_RE = re.compile(r"^resource://([0-9a-f]{64})$")


class ExternalHandoffPathError(ValueError):
    """A mailbox path is not authorized by the local application workspace."""


def _attachment_ref_for_resource(resource: Mapping[str, Any]) -> str:
    uri = str(resource.get("uri") or "").strip()
    if uri.startswith("workspace://"):
        return uri
    if uri.startswith("project://"):
        return "workspace://" + uri[len("project://") :]
    digest = str(resource.get("sha256") or "").strip()
    if not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise ExternalHandoffPathError(
            "external resource has no valid content identity"
        )
    return f"resource://{digest}"


def payload_for_contract_validation(
    payload: Mapping[str, Any],
) -> dict[str, Any]:
    """Adapt eager mailbox refs to the registry's full identity invariant.

    The registry validates ``attachment_paths`` as a complete resource
    identity list.  At the mailbox boundary that same field is deliberately
    narrowed to eager resources.  Verify that narrowing exactly, then restore
    the full identity list only in the temporary validation copy.
    """

    validation_payload = deepcopy(dict(payload))
    resources = payload.get("resources")
    if not isinstance(resources, list):
        return validation_payload
    all_uris: list[str] = []
    eager_uris: list[str] = []
    for item in resources:
        if not isinstance(item, Mapping):
            continue
        attachment_ref = _attachment_ref_for_resource(item)
        all_uris.append(attachment_ref)
        if (
            str(item.get("load_policy") or "").strip().lower()
            != "on_demand"
        ):
            eager_uris.append(attachment_ref)
    raw_attachment_refs = payload.get("attachment_paths")
    if not isinstance(raw_attachment_refs, list) or any(
        not isinstance(item, str) for item in raw_attachment_refs
    ):
        raise ExternalHandoffPathError(
            "variant attachment_paths must be an eager URI array"
        )
    if raw_attachment_refs != eager_uris:
        raise ExternalHandoffPathError(
            "variant attachment_paths do not match eager resources"
        )
    validation_payload["attachment_paths"] = all_uris
    return validation_payload


def _path_key(path: Path) -> str:
    return os.path.normcase(str(path))


def _is_inside(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
    except ValueError:
        return False
    return True


def _resolve_root(raw_path: Path | str) -> Path:
    try:
        path = Path(raw_path)
        if path.is_symlink():
            raise ExternalHandoffPathError("trusted root cannot be a symlink")
        resolved = path.resolve(strict=True)
    except (OSError, RuntimeError, TypeError, ValueError) as exc:
        raise ExternalHandoffPathError("trusted root is invalid") from exc
    if not resolved.is_dir():
        raise ExternalHandoffPathError("trusted root must be a directory")
    return resolved


def normalize_trusted_roots(
    roots: Iterable[Path | str],
) -> tuple[Path, ...]:
    result: list[Path] = []
    seen: set[str] = set()
    for raw_root in roots:
        try:
            root = _resolve_root(raw_root)
        except ExternalHandoffPathError:
            continue
        key = _path_key(root)
        if key in seen:
            continue
        seen.add(key)
        result.append(root)
    return tuple(result)


def resolve_workspace_within_roots(
    raw_workspace: Path | str,
    *,
    trusted_roots: Iterable[Path | str],
) -> Path:
    roots = normalize_trusted_roots(trusted_roots)
    if not roots:
        raise ExternalHandoffPathError(
            "no application-owned trusted workspace is configured"
        )
    workspace = _resolve_root(raw_workspace)
    if not any(_is_inside(workspace, root) for root in roots):
        raise ExternalHandoffPathError(
            "mailbox workspace is outside application-owned roots"
        )
    return workspace


def resolve_file_within_roots(
    raw_path: Path | str,
    *,
    trusted_roots: Iterable[Path | str],
) -> Path:
    roots = normalize_trusted_roots(trusted_roots)
    try:
        path = Path(raw_path)
        if not path.is_absolute():
            raise ExternalHandoffPathError("mailbox file path must be absolute")
        if path.is_symlink():
            raise ExternalHandoffPathError("mailbox file cannot be a symlink")
        resolved = path.resolve(strict=True)
    except (OSError, RuntimeError, TypeError, ValueError) as exc:
        if isinstance(exc, ExternalHandoffPathError):
            raise
        raise ExternalHandoffPathError("mailbox file path is invalid") from exc
    if not resolved.is_file():
        raise ExternalHandoffPathError("mailbox path must name a file")
    if not any(_is_inside(resolved, root) for root in roots):
        raise ExternalHandoffPathError(
            "mailbox file is outside application-owned roots"
        )
    return resolved


@dataclass(frozen=True)
class _ResourceExpectation:
    ref: str
    sha256: str | None
    size_bytes: int | None


def _resource_expectations_by_policy(
    payload: Mapping[str, Any],
) -> tuple[tuple[_ResourceExpectation, ...], tuple[_ResourceExpectation, ...]]:
    resources = payload.get("resources")
    if isinstance(resources, list):
        eager: list[_ResourceExpectation] = []
        on_demand: list[_ResourceExpectation] = []
        for item in resources:
            if not isinstance(item, Mapping):
                continue
            ref = _attachment_ref_for_resource(item)
            digest = str(item.get("sha256") or "").strip()
            if not re.fullmatch(r"[0-9a-f]{64}", digest):
                raise ExternalHandoffPathError(
                    "resource has no valid SHA-256 identity"
                )
            raw_size = item.get("size_bytes")
            if type(raw_size) is not int or raw_size < 0:
                raise ExternalHandoffPathError(
                    "resource has no valid byte-size identity"
                )
            expectation = _ResourceExpectation(
                ref=ref,
                sha256=digest,
                size_bytes=raw_size,
            )
            if (
                str(item.get("load_policy") or "").strip().lower()
                == "on_demand"
            ):
                on_demand.append(expectation)
            else:
                eager.append(expectation)
        return tuple(eager), tuple(on_demand)

    # The minimal experiment intentionally has no resources array.  Its two
    # document references are the complete eager attachment allow-list.
    context = payload.get("context")
    if isinstance(context, Mapping):
        planning = str(context.get("planning") or "").strip()
        canonical = str(context.get("canonical") or "").strip()
        actual_hash = str(
            context.get("actual_canonical_sha256") or ""
        ).strip()
        eager: list[_ResourceExpectation] = []
        if planning:
            eager.append(
                _ResourceExpectation(
                    ref=planning,
                    sha256=None,
                    size_bytes=None,
                )
            )
        if canonical:
            eager.append(
                _ResourceExpectation(
                    ref=canonical,
                    sha256=(
                        actual_hash
                        if re.fullmatch(r"[0-9a-f]{64}", actual_hash)
                        else None
                    ),
                    size_bytes=None,
                )
            )
        return tuple(eager), ()
    return (), ()


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _matches_ref(path: Path, ref: str, workspace: Path) -> bool:
    if ref.startswith("workspace://"):
        relative_text = ref[len("workspace://") :]
        relative = PurePosixPath(relative_text)
        if relative.is_absolute() or any(
            part in {"", ".", ".."} for part in relative.parts
        ):
            return False
        try:
            expected = (workspace / Path(*relative.parts)).resolve(strict=True)
        except (OSError, RuntimeError):
            return False
        return expected == path
    match = _RESOURCE_URI_RE.fullmatch(ref)
    if match is not None:
        return _sha256(path) == match.group(1)
    return False


def _matches_expectation(
    path: Path,
    expectation: _ResourceExpectation,
    workspace: Path,
    *,
    actual_sha256: str,
    actual_size_bytes: int,
) -> bool:
    resource_match = _RESOURCE_URI_RE.fullmatch(expectation.ref)
    if resource_match is None and not _matches_ref(
        path,
        expectation.ref,
        workspace,
    ):
        return False
    if (
        expectation.size_bytes is not None
        and actual_size_bytes != expectation.size_bytes
    ):
        return False
    expected_hash = expectation.sha256
    if resource_match is not None:
        expected_hash = resource_match.group(1)
    if expected_hash is not None and actual_sha256 != expected_hash:
        return False
    return True


def select_eager_variant_attachment_paths(
    payload: Mapping[str, Any],
    raw_paths: Iterable[Path | str],
    *,
    workspace_root: Path | str,
    trusted_roots: Iterable[Path | str],
) -> tuple[Path, ...]:
    """Authorize eager resources and discard explicitly on-demand resources.

    A content hash can identify a portable resource only after the actual file
    has independently passed the application-owned workspace boundary.
    """

    roots = normalize_trusted_roots(trusted_roots)
    workspace = resolve_workspace_within_roots(
        workspace_root,
        trusted_roots=roots,
    )
    eager_expectations, on_demand_expectations = (
        _resource_expectations_by_policy(payload)
    )
    result: list[Path] = []
    seen: set[str] = set()
    matched_eager: set[int] = set()
    for raw_path in raw_paths:
        candidate = resolve_file_within_roots(
            raw_path,
            trusted_roots=roots,
        )
        actual_size_bytes = candidate.stat().st_size
        actual_sha256 = _sha256(candidate)
        if any(
            _matches_expectation(
                candidate,
                expectation,
                workspace,
                actual_sha256=actual_sha256,
                actual_size_bytes=actual_size_bytes,
            )
            for expectation in on_demand_expectations
        ):
            raise ExternalHandoffPathError(
                "on-demand resource cannot be an eager mailbox attachment"
            )
        matching_indexes = {
            index
            for index, expectation in enumerate(eager_expectations)
            if _matches_expectation(
                candidate,
                expectation,
                workspace,
                actual_sha256=actual_sha256,
                actual_size_bytes=actual_size_bytes,
            )
        }
        if not matching_indexes:
            raise ExternalHandoffPathError(
                "mailbox attachment is missing or differs from its eager identity"
            )
        matched_eager.update(matching_indexes)
        key = _path_key(candidate)
        if key in seen:
            continue
        seen.add(key)
        result.append(candidate)
    missing_indexes = set(range(len(eager_expectations))) - matched_eager
    if missing_indexes:
        raise ExternalHandoffPathError(
            "mailbox attachment list does not cover all eager resources"
        )
    return tuple(result)
