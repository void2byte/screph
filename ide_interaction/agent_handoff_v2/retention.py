"""Reference-aware, previewable retention for Agent Handoff v2 artifacts."""

from __future__ import annotations

import json
import os
import re
import stat
import tempfile
import threading
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

from .control_store import ControlStore
from .errors import InvalidContractError
from .receipts import export_delivery_receipt
from utils.app_paths import get_runtime_file


_OPAQUE_ID = re.compile(r"^[0-9A-HJKMNP-TV-Z]{26}$")
_ACTIVE_DELIVERY_STATES = frozenset(
    {
        "reserved",
        "materializing",
        "ready_for_dispatch",
        "leased",
        "submitted",
        "running",
    }
)
_SETTLED_DELIVERY_STATES = frozenset(
    {
        "materialization_failed",
        "failed",
        "cancelled",
        "materialized",
        "adapter_accepted",
        "prepared_for_user",
        "terminal",
    }
)
_MAX_TREE_ENTRIES = 100_000
_MAX_TREE_BYTES = 17 * 1024 * 1024 * 1024
_MAX_POINTER_BYTES = 64 * 1024
_MAX_MANIFEST_BYTES = 4 * 1024 * 1024
_MAX_REPORT_ITEMS = 10_000
_MAX_EXPORTED_RECEIPTS = 1_000
_EXPORTED_RECEIPT_AGE_DAYS = 90
_BACKGROUND_INTERVAL_SECONDS = 24 * 60 * 60
_BACKGROUND_LOCK = threading.Lock()
_BACKGROUND_RUNNING = False


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _parse_time(value: Any) -> datetime:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except Exception:
        return datetime.min.replace(tzinfo=UTC)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _is_reparse(info: os.stat_result) -> bool:
    attributes = int(getattr(info, "st_file_attributes", 0) or 0)
    flag = int(getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0) or 0)
    return bool(flag and attributes & flag)


def _assert_plain_path(path: Path, *, root: Path, label: str) -> None:
    absolute_root = Path(os.path.abspath(root))
    absolute_path = Path(os.path.abspath(path))
    try:
        relative = absolute_path.relative_to(absolute_root)
    except ValueError as exc:
        raise InvalidContractError(f"{label} escapes its retention root") from exc
    current = absolute_root
    for part in ((), *[(item,) for item in relative.parts]):
        if part:
            current = current / part[0]
        if not current.exists():
            continue
        info = current.lstat()
        if stat.S_ISLNK(info.st_mode) or _is_reparse(info):
            raise InvalidContractError(
                f"{label} traverses a symlink/reparse point: {current}"
            )


def _bounded_regular_json(
    path: Path,
    *,
    limit: int,
    label: str,
) -> dict[str, Any]:
    info = path.lstat()
    if (
        not stat.S_ISREG(info.st_mode)
        or stat.S_ISLNK(info.st_mode)
        or _is_reparse(info)
        or info.st_size < 0
        or info.st_size > limit
    ):
        raise InvalidContractError(f"{label} is not a bounded regular file")
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
    if len(raw) != info.st_size or len(raw) > limit:
        raise InvalidContractError(f"{label} changed while reading")
    payload = json.loads(raw.decode("utf-8"))
    if not isinstance(payload, dict):
        raise InvalidContractError(f"{label} must contain a JSON object")
    return payload


def _tree_inventory(path: Path) -> tuple[int, int]:
    if not path.exists():
        return 0, 0
    root_info = path.lstat()
    if stat.S_ISLNK(root_info.st_mode) or _is_reparse(root_info):
        raise InvalidContractError("retention target is a symlink/reparse point")
    if stat.S_ISREG(root_info.st_mode):
        return 1, int(root_info.st_size)
    if not stat.S_ISDIR(root_info.st_mode):
        raise InvalidContractError("retention target is not a regular tree")
    entries = 1
    total = 0
    pending = [path]
    while pending:
        parent = pending.pop()
        with os.scandir(_extended_windows_path(parent)) as iterator:
            for entry in iterator:
                info = entry.stat(follow_symlinks=False)
                entries += 1
                if entries > _MAX_TREE_ENTRIES:
                    raise InvalidContractError(
                        "retention target exceeds the entry limit"
                    )
                if entry.is_symlink() or _is_reparse(info):
                    raise InvalidContractError(
                        "retention target contains a symlink/reparse point"
                    )
                item = Path(entry.path)
                if stat.S_ISDIR(info.st_mode):
                    pending.append(item)
                elif stat.S_ISREG(info.st_mode):
                    total += int(info.st_size)
                    if total > _MAX_TREE_BYTES:
                        raise InvalidContractError(
                            "retention target exceeds the byte limit"
                        )
                else:
                    raise InvalidContractError(
                        "retention target contains a non-regular entry"
                    )
    return entries, total


def _delete_plain_tree(path: Path) -> tuple[int, int]:
    entries, total = _tree_inventory(path)
    if not path.exists():
        return 0, 0
    if path.is_file():
        os.unlink(_extended_windows_path(path))
        return 1, total
    directories: list[Path] = []
    files: list[Path] = []
    pending = [path]
    while pending:
        parent = pending.pop()
        directories.append(parent)
        with os.scandir(_extended_windows_path(parent)) as iterator:
            for entry in iterator:
                info = entry.stat(follow_symlinks=False)
                item = Path(entry.path)
                if stat.S_ISDIR(info.st_mode):
                    pending.append(item)
                else:
                    files.append(item)
    for item in files:
        os.unlink(_extended_windows_path(item))
    for item in sorted(directories, key=lambda value: len(value.parts), reverse=True):
        os.rmdir(_extended_windows_path(item))
    return entries, total


def _extended_windows_path(path: Path) -> str:
    raw = os.fspath(path.resolve())
    if os.name != "nt" or raw.startswith("\\\\?\\"):
        return raw
    if raw.startswith("\\\\"):
        return "\\\\?\\UNC\\" + raw[2:]
    return "\\\\?\\" + raw


@dataclass(frozen=True)
class RetentionPolicy:
    settled_age_days: int = 30
    max_settled_deliveries_per_workspace: int = 100
    max_workspace_bytes: int = 1024 * 1024 * 1024
    generation_age_days: int = 30
    max_generations_per_project: int = 20

    def __post_init__(self) -> None:
        limits = {
            "settled_age_days": (self.settled_age_days, 1, 3650),
            "max_settled_deliveries_per_workspace": (
                self.max_settled_deliveries_per_workspace,
                1,
                10_000,
            ),
            "max_workspace_bytes": (
                self.max_workspace_bytes,
                16 * 1024 * 1024,
                100 * 1024 * 1024 * 1024,
            ),
            "generation_age_days": (self.generation_age_days, 1, 3650),
            "max_generations_per_project": (
                self.max_generations_per_project,
                1,
                10_000,
            ),
        }
        for name, (value, minimum, maximum) in limits.items():
            if (
                isinstance(value, bool)
                or not isinstance(value, int)
                or not minimum <= value <= maximum
            ):
                raise InvalidContractError(
                    f"invalid retention policy {name}: {value!r}"
                )


@dataclass(frozen=True)
class RetentionItem:
    kind: str
    identifier: str
    path: str
    size_bytes: int
    action: str
    reason: str


@dataclass(frozen=True)
class RetentionReport:
    dry_run: bool
    generated_at: str
    removed_files: int
    removed_bytes: int
    removed_delivery_rows: int
    items: tuple[RetentionItem, ...]
    protected_counts: Mapping[str, int]
    errors: tuple[str, ...]

    @property
    def candidate_count(self) -> int:
        return sum(1 for item in self.items if item.action == "remove")


@dataclass(frozen=True)
class _DeliveryCandidate:
    row: Mapping[str, Any]
    bundle_path: Path | None
    transport_artifacts: tuple[Path, ...]
    size_bytes: int
    reason: str


@dataclass(frozen=True)
class _GenerationCandidate:
    root: Path
    generation_id: str
    path: Path
    size_bytes: int
    reason: str


@dataclass(frozen=True)
class _CasCandidate:
    root: Path
    path: Path
    size_bytes: int


@dataclass(frozen=True)
class _ReceiptCandidate:
    root: Path
    path: Path
    size_bytes: int
    reason: str


@dataclass(frozen=True)
class _Plan:
    report: RetentionReport
    deliveries: tuple[_DeliveryCandidate, ...]
    generations: tuple[_GenerationCandidate, ...]
    cas_objects: tuple[_CasCandidate, ...]
    receipts: tuple[_ReceiptCandidate, ...]
    absent_generation_roots: tuple[Path, ...]
    recovery_quarantines: tuple[Path, ...]


class AgentHandoffRetentionManager:
    """Plan and execute bounded retention without following filesystem links."""

    def __init__(
        self,
        *,
        control_store: ControlStore | None = None,
        policy: RetentionPolicy | None = None,
        receipt_root: Path | None = None,
        now: Callable[[], datetime] = _utc_now,
    ) -> None:
        self.control_store = control_store or ControlStore()
        self.policy = policy or RetentionPolicy()
        self.receipt_root = Path(receipt_root) if receipt_root is not None else None
        self._now = now

    def _resolved_receipt_root(self) -> Path:
        return Path(
            self.receipt_root
            or get_runtime_file(
                "runtime",
                "agent_handoff",
                "v2",
                "exported_receipts",
            )
        )

    @staticmethod
    def _delivery_bundle_path(row: Mapping[str, Any]) -> Path | None:
        raw = str(row.get("bundle_path") or "").strip()
        if not raw:
            return None
        delivery_id = str(row.get("delivery_id") or "")
        candidate = Path(raw)
        try:
            plan = json.loads(str(row.get("materialization_plan_json") or "{}"))
        except Exception as exc:
            raise InvalidContractError(
                f"invalid materialization plan for {delivery_id}"
            ) from exc
        workspace_raw = str(plan.get("workspace") or "").strip()
        if not candidate.is_absolute() or not workspace_raw:
            raise InvalidContractError(
                f"delivery {delivery_id} has no absolute workspace bundle"
            )
        workspace = Path(workspace_raw)
        expected = (
            workspace / "screph_agent_handoff" / "v2" / "deliveries" / delivery_id
        )
        if os.path.normcase(os.path.abspath(candidate)) != os.path.normcase(
            os.path.abspath(expected)
        ):
            raise InvalidContractError(
                f"delivery {delivery_id} bundle path is outside its workspace"
            )
        _assert_plain_path(candidate, root=workspace, label="delivery bundle")
        return candidate

    @staticmethod
    def _generation_root_from_row(row: Mapping[str, Any]) -> Path | None:
        try:
            plan = json.loads(str(row.get("materialization_plan_json") or "{}"))
        except Exception:
            return None
        raw = str(plan.get("generation_root") or "").strip()
        return Path(raw) if raw else None

    @staticmethod
    def _transport_artifacts_for_delivery(
        row: Mapping[str, Any],
        evidence_rows: Iterable[Mapping[str, Any]],
    ) -> tuple[Path, ...]:
        delivery_id = str(row.get("delivery_id") or "")
        profile = str(row.get("adapter_profile_id") or "")
        try:
            plan = json.loads(str(row.get("materialization_plan_json") or "{}"))
        except Exception as exc:
            raise InvalidContractError(
                f"invalid materialization plan for {delivery_id}"
            ) from exc
        workspace_raw = str(plan.get("workspace") or "").strip()
        workspace = Path(workspace_raw) if workspace_raw else None
        request_path: Path | None = None
        for evidence in evidence_rows:
            try:
                summary = json.loads(str(evidence.get("summary_json") or "{}"))
            except Exception:
                continue
            raw = str(summary.get("request_path") or "").strip()
            if raw:
                request_path = Path(raw)
                break
        if request_path is None:
            return ()
        if not request_path.is_absolute():
            raise InvalidContractError(
                f"transport request for {delivery_id} is not absolute"
            )

        expected_parent: Path
        extra: list[Path] = []
        if profile == "codex_vscode_manual_bridge":
            if workspace is None:
                raise InvalidContractError("Codex retention has no workspace")
            expected_parent = workspace / "codex_artifacts" / "requests"
            if request_path.name != f"screph_v2_{delivery_id}.json":
                raise InvalidContractError(
                    "Codex request does not match its delivery ID"
                )
            extra.append(
                workspace
                / "codex_artifacts"
                / "responses"
                / f"{request_path.stem}.bridge.json"
            )
        elif profile == "pearai_manual":
            if workspace is None:
                raise InvalidContractError("PearAI retention has no workspace")
            expected_parent = workspace / "pearai_artifacts" / "requests"
            if not re.fullmatch(r"\d{8}_\d{6}_\d{6}\.json", request_path.name):
                raise InvalidContractError("PearAI request name is invalid")
            extra.append(
                workspace
                / "pearai_artifacts"
                / "responses"
                / f"{request_path.stem}.bridge.json"
            )
        elif profile == "codex_desktop":
            if workspace is None:
                raise InvalidContractError("Codex Desktop retention has no workspace")
            expected_parent = workspace / "screph_agent_handoff" / "v2" / "desktop_prompts"
            if request_path.name != f"{delivery_id}.md":
                raise InvalidContractError("Codex Desktop prompt does not match its delivery ID")
        elif profile == "generic_manual_bundle":
            if workspace is None:
                raise InvalidContractError("generic manual retention has no workspace")
            expected_parent = (
                workspace / "screph_agent_handoff" / "v2" / "manual_requests"
            )
            if request_path.name != f"{delivery_id}.json":
                raise InvalidContractError(
                    "generic manual request does not match its delivery ID"
                )
        elif profile == "trae_window_manual":
            from ide_interaction.runtime_paths import get_trae_log_dir

            expected_parent = get_trae_log_dir().parent / "requests"
            if not re.fullmatch(
                r"\d{8}_\d{6}_\d{6}_[A-Za-z0-9_-]+\.txt",
                request_path.name,
            ):
                raise InvalidContractError("Trae request name is invalid")
        else:
            # Some adapters have no request artifact outside the immutable
            # bundle.  An unexpected path is retained rather than trusted.
            raise InvalidContractError(
                f"adapter {profile!r} has no retention path contract"
            )
        if os.path.normcase(os.path.abspath(request_path.parent)) != (
            os.path.normcase(os.path.abspath(expected_parent))
        ):
            raise InvalidContractError(
                f"transport request for {delivery_id} escapes its adapter root"
            )
        root = (
            workspace
            if workspace is not None and profile != "trae_window_manual"
            else expected_parent.parent
        )
        paths = [request_path, *extra]
        for candidate in paths:
            _assert_plain_path(candidate, root=root, label="transport artifact")
        return tuple(dict.fromkeys(paths))

    def _plan_deliveries(
        self,
        rows: tuple[dict[str, Any], ...],
        transport_evidence: tuple[dict[str, Any], ...],
        *,
        now: datetime,
        items: list[RetentionItem],
        protected: dict[str, int],
        errors: list[str],
    ) -> tuple[_DeliveryCandidate, ...]:
        evidence_by_delivery: dict[str, list[dict[str, Any]]] = {}
        for evidence in transport_evidence:
            evidence_by_delivery.setdefault(
                str(evidence.get("delivery_id") or ""),
                [],
            ).append(evidence)
        grouped: dict[
            str,
            list[tuple[dict[str, Any], Path | None, tuple[Path, ...], int]],
        ] = {}
        for row in rows:
            delivery_id = str(row["delivery_id"])
            state = str(row["state"])
            if state in _ACTIVE_DELIVERY_STATES:
                protected["active_delivery"] = protected.get("active_delivery", 0) + 1
                continue
            if state not in _SETTLED_DELIVERY_STATES:
                protected["unknown_delivery_state"] = (
                    protected.get("unknown_delivery_state", 0) + 1
                )
                errors.append(
                    f"{delivery_id}: unknown delivery state {state!r}; retained"
                )
                continue
            try:
                bundle = self._delivery_bundle_path(row)
                artifacts = self._transport_artifacts_for_delivery(
                    row,
                    evidence_by_delivery.get(delivery_id, ()),
                )
                size = _tree_inventory(bundle)[1] if bundle is not None else 0
                size += sum(
                    _tree_inventory(path)[1] for path in artifacts if path.exists()
                )
            except Exception as exc:
                protected["invalid_delivery_path"] = (
                    protected.get("invalid_delivery_path", 0) + 1
                )
                errors.append(f"{delivery_id}: {exc}")
                continue
            workspace = (
                str(bundle.parent.parent.parent.parent)
                if bundle is not None
                else str(
                    json.loads(str(row.get("materialization_plan_json") or "{}")).get(
                        "workspace"
                    )
                    or "<unmaterialized>"
                )
            )
            grouped.setdefault(workspace, []).append((row, bundle, artifacts, size))

        candidates: list[_DeliveryCandidate] = []
        cutoff = now - timedelta(days=self.policy.settled_age_days)
        for values in grouped.values():
            values.sort(
                key=lambda entry: (
                    _parse_time(entry[0]["updated_at"]),
                    str(entry[0]["delivery_id"]),
                ),
                reverse=True,
            )
            retained_bytes = 0
            for index, (row, bundle, artifacts, size) in enumerate(values):
                reasons: list[str] = []
                if _parse_time(row["updated_at"]) <= cutoff:
                    reasons.append("age_limit")
                if index >= self.policy.max_settled_deliveries_per_workspace:
                    reasons.append("count_limit")
                if retained_bytes + size > self.policy.max_workspace_bytes:
                    reasons.append("size_limit")
                if reasons:
                    reason = "+".join(reasons)
                    candidate = _DeliveryCandidate(
                        row=row,
                        bundle_path=bundle,
                        transport_artifacts=artifacts,
                        size_bytes=size,
                        reason=reason,
                    )
                    candidates.append(candidate)
                    if len(items) < _MAX_REPORT_ITEMS:
                        items.append(
                            RetentionItem(
                                kind="delivery_bundle",
                                identifier=str(row["delivery_id"]),
                                path=str(bundle or ""),
                                size_bytes=size,
                                action="remove",
                                reason=reason,
                            )
                        )
                else:
                    retained_bytes += size
                    protected["recent_settled_delivery"] = (
                        protected.get("recent_settled_delivery", 0) + 1
                    )
        return tuple(candidates)

    @staticmethod
    def _validated_generation_root(path: Path) -> Path:
        root = Path(path)
        if (
            not root.is_absolute()
            or root.name != "v2"
            or root.parent.name != "agent_handoff"
            or not root.parent.parent.name.endswith("_artifacts")
        ):
            raise InvalidContractError(f"invalid registered generation root: {root}")
        if root.exists():
            _assert_plain_path(
                root,
                root=root.parent.parent.parent,
                label="generation root",
            )
        return root

    @staticmethod
    def _current_generation_id(root: Path) -> str:
        pointer = _bounded_regular_json(
            root / "current.json",
            limit=_MAX_POINTER_BYTES,
            label="generation pointer",
        )
        generation_id = str(pointer.get("generation_id") or "")
        if not _OPAQUE_ID.fullmatch(generation_id):
            raise InvalidContractError("generation pointer has invalid ID")
        expected = f"generations/{generation_id}/manifest.json"
        if pointer.get("manifest_ref") != expected:
            raise InvalidContractError("generation pointer has unsafe manifest ref")
        return generation_id

    @staticmethod
    def _generation_object_refs(generation_dir: Path) -> set[str]:
        manifest = _bounded_regular_json(
            generation_dir / "manifest.json",
            limit=_MAX_MANIFEST_BYTES,
            label="generation manifest",
        )
        refs: set[str] = set()
        resources = manifest.get("resources")
        if not isinstance(resources, list):
            raise InvalidContractError("generation resources must be an array")
        for resource in resources:
            if not isinstance(resource, dict):
                raise InvalidContractError("generation resource must be an object")
            ref = str(resource.get("object_ref") or "")
            candidate = Path(ref)
            if (
                candidate.is_absolute()
                or candidate.drive
                or "\\" in ref
                or ".." in candidate.parts
                or candidate.parts[:2] != ("objects", "sha256")
            ):
                raise InvalidContractError("generation has unsafe CAS object ref")
            refs.add(candidate.as_posix())
        return refs

    def _plan_generations_and_cas(
        self,
        *,
        rows: tuple[dict[str, Any], ...],
        delivery_candidates: tuple[_DeliveryCandidate, ...],
        registered_roots: tuple[dict[str, Any], ...],
        now: datetime,
        items: list[RetentionItem],
        protected: dict[str, int],
        errors: list[str],
    ) -> tuple[tuple[_GenerationCandidate, ...], tuple[_CasCandidate, ...]]:
        removed_delivery_ids = {
            str(candidate.row["delivery_id"]) for candidate in delivery_candidates
        }
        roots: dict[str, Path] = {}
        for entry in registered_roots:
            raw = str(entry.get("root_path") or "").strip()
            if raw:
                roots[os.path.normcase(os.path.abspath(raw))] = Path(raw)
        for row in rows:
            root = self._generation_root_from_row(row)
            if root is not None:
                roots[os.path.normcase(os.path.abspath(root))] = root

        active_by_root: dict[str, set[str]] = {}
        for row in rows:
            if str(row["delivery_id"]) in removed_delivery_ids:
                continue
            root = self._generation_root_from_row(row)
            if root is None:
                continue
            key = os.path.normcase(os.path.abspath(root))
            active_by_root.setdefault(key, set()).add(str(row["generation_id"]))

        generation_candidates: list[_GenerationCandidate] = []
        cas_candidates: list[_CasCandidate] = []
        cutoff = now - timedelta(days=self.policy.generation_age_days)
        for key, raw_root in roots.items():
            try:
                root = self._validated_generation_root(raw_root)
                if not root.exists():
                    continue
                current_id = self._current_generation_id(root)
                generations_dir = root / "generations"
                _assert_plain_path(
                    generations_dir,
                    root=root,
                    label="generations directory",
                )
                generation_dirs = []
                if generations_dir.exists():
                    for child in generations_dir.iterdir():
                        if child.is_dir() and _OPAQUE_ID.fullmatch(child.name):
                            _assert_plain_path(
                                child,
                                root=generations_dir,
                                label="generation directory",
                            )
                            generation_dirs.append(child)
                generation_dirs.sort(
                    key=lambda path: (path.stat().st_mtime_ns, path.name),
                    reverse=True,
                )
                hard_roots = set(active_by_root.get(key, set()))
                hard_roots.add(current_id)
                available_slots = max(
                    0,
                    self.policy.max_generations_per_project - len(hard_roots),
                )
                kept_unreferenced = 0
                removed_ids: set[str] = set()
                for generation_dir in generation_dirs:
                    generation_id = generation_dir.name
                    if generation_id in hard_roots:
                        protected["referenced_generation"] = (
                            protected.get("referenced_generation", 0) + 1
                        )
                        continue
                    modified = datetime.fromtimestamp(
                        generation_dir.stat().st_mtime,
                        tz=UTC,
                    )
                    reasons: list[str] = []
                    if modified <= cutoff:
                        reasons.append("age_limit")
                    if kept_unreferenced >= available_slots:
                        reasons.append("count_limit")
                    if not reasons:
                        kept_unreferenced += 1
                        protected["recent_generation"] = (
                            protected.get("recent_generation", 0) + 1
                        )
                        continue
                    size = _tree_inventory(generation_dir)[1]
                    removed_ids.add(generation_id)
                    reason = "+".join(reasons)
                    generation_candidates.append(
                        _GenerationCandidate(
                            root=root,
                            generation_id=generation_id,
                            path=generation_dir,
                            size_bytes=size,
                            reason=reason,
                        )
                    )
                    if len(items) < _MAX_REPORT_ITEMS:
                        items.append(
                            RetentionItem(
                                kind="generation",
                                identifier=generation_id,
                                path=str(generation_dir),
                                size_bytes=size,
                                action="remove",
                                reason=reason,
                            )
                        )

                referenced_objects: set[str] = set()
                manifest_failed = False
                for generation_dir in generation_dirs:
                    if generation_dir.name in removed_ids:
                        continue
                    try:
                        referenced_objects.update(
                            self._generation_object_refs(generation_dir)
                        )
                    except Exception as exc:
                        manifest_failed = True
                        errors.append(
                            f"{generation_dir}: cannot mark CAS references: {exc}"
                        )
                        break
                objects_root = root / "objects" / "sha256"
                if not objects_root.exists() or manifest_failed:
                    if manifest_failed:
                        protected["cas_manifest_failure"] = (
                            protected.get("cas_manifest_failure", 0) + 1
                        )
                    continue
                _assert_plain_path(
                    objects_root,
                    root=root,
                    label="CAS root",
                )
                for prefix in objects_root.iterdir():
                    if not prefix.is_dir() or not re.fullmatch(
                        r"[0-9a-f]{2}",
                        prefix.name,
                    ):
                        protected["unknown_cas_entry"] = (
                            protected.get("unknown_cas_entry", 0) + 1
                        )
                        continue
                    _assert_plain_path(prefix, root=objects_root, label="CAS prefix")
                    for object_path in prefix.iterdir():
                        info = object_path.lstat()
                        if (
                            not stat.S_ISREG(info.st_mode)
                            or stat.S_ISLNK(info.st_mode)
                            or _is_reparse(info)
                        ):
                            protected["unsafe_cas_entry"] = (
                                protected.get("unsafe_cas_entry", 0) + 1
                            )
                            continue
                        relative = object_path.relative_to(root).as_posix()
                        if relative in referenced_objects:
                            protected["referenced_cas_object"] = (
                                protected.get("referenced_cas_object", 0) + 1
                            )
                            continue
                        candidate = _CasCandidate(
                            root=root,
                            path=object_path,
                            size_bytes=int(info.st_size),
                        )
                        cas_candidates.append(candidate)
                        if len(items) < _MAX_REPORT_ITEMS:
                            items.append(
                                RetentionItem(
                                    kind="cas_object",
                                    identifier=object_path.stem,
                                    path=str(object_path),
                                    size_bytes=int(info.st_size),
                                    action="remove",
                                    reason="unreferenced_mark_and_sweep",
                                )
                            )
            except Exception as exc:
                protected["invalid_generation_root"] = (
                    protected.get("invalid_generation_root", 0) + 1
                )
                errors.append(f"{raw_root}: {exc}")
        return tuple(generation_candidates), tuple(cas_candidates)

    def _plan_receipts(
        self,
        *,
        now: datetime,
        protected_delivery_ids: frozenset[str],
        items: list[RetentionItem],
        protected: dict[str, int],
        errors: list[str],
    ) -> tuple[_ReceiptCandidate, ...]:
        root = self._resolved_receipt_root()
        if not root.exists():
            return ()
        try:
            _assert_plain_path(root, root=root.parent, label="receipt root")
            info = root.lstat()
            if not stat.S_ISDIR(info.st_mode):
                raise InvalidContractError("receipt root is not a directory")
            receipts: list[Path] = []
            entries = 0
            for task_dir in root.iterdir():
                if task_dir.name == ".retention_quarantine":
                    continue
                entries += 1
                if entries > _MAX_TREE_ENTRIES:
                    raise InvalidContractError("receipt root exceeds entry limit")
                task_info = task_dir.lstat()
                if (
                    not stat.S_ISDIR(task_info.st_mode)
                    or stat.S_ISLNK(task_info.st_mode)
                    or _is_reparse(task_info)
                    or not _OPAQUE_ID.fullmatch(task_dir.name)
                ):
                    protected["unknown_receipt_entry"] = (
                        protected.get("unknown_receipt_entry", 0) + 1
                    )
                    continue
                for receipt in task_dir.iterdir():
                    entries += 1
                    if entries > _MAX_TREE_ENTRIES:
                        raise InvalidContractError("receipt root exceeds entry limit")
                    receipt_info = receipt.lstat()
                    if (
                        not stat.S_ISREG(receipt_info.st_mode)
                        or stat.S_ISLNK(receipt_info.st_mode)
                        or _is_reparse(receipt_info)
                        or receipt.suffix != ".json"
                        or not _OPAQUE_ID.fullmatch(receipt.stem)
                    ):
                        protected["unknown_receipt_entry"] = (
                            protected.get("unknown_receipt_entry", 0) + 1
                        )
                        continue
                    if receipt.stem in protected_delivery_ids:
                        protected["receipt_pending_refresh"] = (
                            protected.get("receipt_pending_refresh", 0) + 1
                        )
                        continue
                    receipts.append(receipt)
            receipts.sort(
                key=lambda path: (path.stat().st_mtime_ns, str(path)),
                reverse=True,
            )
            cutoff = now - timedelta(days=_EXPORTED_RECEIPT_AGE_DAYS)
            candidates: list[_ReceiptCandidate] = []
            for index, receipt in enumerate(receipts):
                info = receipt.lstat()
                reasons: list[str] = []
                modified = datetime.fromtimestamp(info.st_mtime, tz=UTC)
                if modified <= cutoff:
                    reasons.append("age_limit")
                if index >= _MAX_EXPORTED_RECEIPTS:
                    reasons.append("count_limit")
                if not reasons:
                    protected["recent_receipt"] = protected.get("recent_receipt", 0) + 1
                    continue
                reason = "+".join(reasons)
                candidate = _ReceiptCandidate(
                    root=root,
                    path=receipt,
                    size_bytes=int(info.st_size),
                    reason=reason,
                )
                candidates.append(candidate)
                if len(items) < _MAX_REPORT_ITEMS:
                    items.append(
                        RetentionItem(
                            kind="diagnostic_receipt",
                            identifier=receipt.stem,
                            path=str(receipt),
                            size_bytes=int(info.st_size),
                            action="remove",
                            reason=reason,
                        )
                    )
            return tuple(candidates)
        except Exception as exc:
            protected["invalid_receipt_root"] = (
                protected.get("invalid_receipt_root", 0) + 1
            )
            errors.append(f"{root}: {exc}")
            return ()

    def plan(self) -> _Plan:
        inventory = self.control_store.retention_inventory()
        rows = tuple(dict(row) for row in inventory["deliveries"])
        roots = tuple(dict(row) for row in inventory["generation_roots"])
        transport_evidence = tuple(dict(row) for row in inventory["transport_evidence"])
        now = self._now().astimezone(UTC)
        items: list[RetentionItem] = []
        protected: dict[str, int] = {}
        errors: list[str] = []
        deliveries = self._plan_deliveries(
            rows,
            transport_evidence=transport_evidence,
            now=now,
            items=items,
            protected=protected,
            errors=errors,
        )
        generations, cas_objects = self._plan_generations_and_cas(
            rows=rows,
            delivery_candidates=deliveries,
            registered_roots=roots,
            now=now,
            items=items,
            protected=protected,
            errors=errors,
        )
        receipts = self._plan_receipts(
            now=now,
            protected_delivery_ids=frozenset(
                str(candidate.row["delivery_id"]) for candidate in deliveries
            ),
            items=items,
            protected=protected,
            errors=errors,
        )
        absent_generation_roots: list[Path] = []
        for entry in roots:
            raw = str(entry.get("root_path") or "").strip()
            if not raw:
                continue
            root = Path(raw)
            if not root.exists():
                absent_generation_roots.append(root)
                if len(items) < _MAX_REPORT_ITEMS:
                    items.append(
                        RetentionItem(
                            kind="generation_root_registry",
                            identifier=str(entry.get("project_id") or ""),
                            path=str(root),
                            size_bytes=0,
                            action="remove",
                            reason="registered_root_absent",
                        )
                    )
        recovery_quarantines: dict[str, Path] = {}
        for candidate in deliveries:
            if candidate.bundle_path is not None:
                quarantine = candidate.bundle_path.parent / ".retention_quarantine"
                recovery_quarantines[os.path.normcase(os.path.abspath(quarantine))] = (
                    quarantine
                )
            for artifact in candidate.transport_artifacts:
                quarantine = artifact.parent / ".retention_quarantine"
                recovery_quarantines[os.path.normcase(os.path.abspath(quarantine))] = (
                    quarantine
                )
        for entry in roots:
            raw = str(entry.get("root_path") or "").strip()
            if not raw:
                continue
            root = Path(raw)
            if not root.exists():
                continue
            for quarantine in (
                root / ".retention_quarantine" / "generations",
                root / ".retention_quarantine" / "objects",
            ):
                recovery_quarantines[os.path.normcase(os.path.abspath(quarantine))] = (
                    quarantine
                )
        receipt_quarantine = self._resolved_receipt_root() / ".retention_quarantine"
        recovery_quarantines[os.path.normcase(os.path.abspath(receipt_quarantine))] = (
            receipt_quarantine
        )
        report = RetentionReport(
            dry_run=True,
            generated_at=now.isoformat().replace("+00:00", "Z"),
            removed_files=0,
            removed_bytes=0,
            removed_delivery_rows=0,
            items=tuple(items),
            protected_counts=dict(sorted(protected.items())),
            errors=tuple(errors),
        )
        return _Plan(
            report=report,
            deliveries=deliveries,
            generations=generations,
            cas_objects=cas_objects,
            receipts=receipts,
            absent_generation_roots=tuple(absent_generation_roots),
            recovery_quarantines=tuple(recovery_quarantines.values()),
        )

    @staticmethod
    def _quarantine_and_delete(
        path: Path,
        *,
        quarantine_root: Path,
        identifier: str,
        failure_injector: Callable[[str], None] | None,
    ) -> tuple[int, int]:
        if not path.exists():
            return 0, 0
        quarantine_root.mkdir(parents=True, exist_ok=True)
        _assert_plain_path(
            quarantine_root,
            root=quarantine_root.parent,
            label="retention quarantine",
        )
        target = quarantine_root / f"{identifier}--{uuid.uuid4().hex[:8]}.gc"
        os.replace(
            _extended_windows_path(path),
            _extended_windows_path(target),
        )
        if failure_injector is not None:
            failure_injector("after_quarantine_rename")
        return _delete_plain_tree(target)

    @staticmethod
    def _cleanup_quarantine(quarantine_root: Path) -> tuple[int, int]:
        if not quarantine_root.exists():
            return 0, 0
        _assert_plain_path(
            quarantine_root,
            root=quarantine_root.parent,
            label="retention quarantine",
        )
        removed_files = 0
        removed_bytes = 0
        for child in tuple(quarantine_root.iterdir()):
            if not re.fullmatch(
                r"[0-9A-HJKMNP-TV-Z]{26}--[0-9a-f]{8}\.gc"
                r"|[0-9a-f]{64}(?:\.[A-Za-z0-9]+)?--[0-9a-f]{8}\.gc",
                child.name,
            ):
                continue
            entries, size = _delete_plain_tree(child)
            removed_files += entries
            removed_bytes += size
        try:
            quarantine_root.rmdir()
        except OSError:
            pass
        return removed_files, removed_bytes

    def run(
        self,
        *,
        dry_run: bool = True,
        failure_injector: Callable[[str], None] | None = None,
    ) -> RetentionReport:
        plan = self.plan()
        if dry_run:
            return plan.report
        removed_files = 0
        removed_bytes = 0
        removed_delivery_rows = 0
        errors = list(plan.report.errors)

        for quarantine in plan.recovery_quarantines:
            try:
                recovered_files, recovered_bytes = self._cleanup_quarantine(quarantine)
                removed_files += recovered_files
                removed_bytes += recovered_bytes
            except Exception as exc:
                errors.append(f"{quarantine}: quarantine recovery failed: {exc}")

        for candidate in plan.deliveries:
            delivery_id = str(candidate.row["delivery_id"])
            try:
                if candidate.bundle_path is not None:
                    deliveries_root = candidate.bundle_path.parent
                    quarantine = deliveries_root / ".retention_quarantine"
                    recovered_files, recovered_bytes = self._cleanup_quarantine(
                        quarantine
                    )
                    removed_files += recovered_files
                    removed_bytes += recovered_bytes
                    deleted_files, deleted_bytes = self._quarantine_and_delete(
                        candidate.bundle_path,
                        quarantine_root=quarantine,
                        identifier=delivery_id,
                        failure_injector=failure_injector,
                    )
                    removed_files += deleted_files
                    removed_bytes += deleted_bytes
                for artifact in candidate.transport_artifacts:
                    if not artifact.exists():
                        continue
                    quarantine = artifact.parent / ".retention_quarantine"
                    recovered_files, recovered_bytes = self._cleanup_quarantine(
                        quarantine
                    )
                    removed_files += recovered_files
                    removed_bytes += recovered_bytes
                    deleted_files, deleted_bytes = self._quarantine_and_delete(
                        artifact,
                        quarantine_root=quarantine,
                        identifier=delivery_id,
                        failure_injector=failure_injector,
                    )
                    removed_files += deleted_files
                    removed_bytes += deleted_bytes
                export_delivery_receipt(
                    self.control_store,
                    delivery_id,
                    output_root=self.receipt_root,
                )
                if failure_injector is not None:
                    failure_injector("after_receipt_before_database_prune")
                if self.control_store.prune_settled_delivery(
                    delivery_id=delivery_id,
                    expected_updated_at=str(candidate.row["updated_at"]),
                    allowed_states=tuple(sorted(_SETTLED_DELIVERY_STATES)),
                ):
                    removed_delivery_rows += 1
                else:
                    errors.append(
                        f"{delivery_id}: state changed; database history retained"
                    )
            except Exception as exc:
                if failure_injector is not None:
                    raise
                errors.append(f"{delivery_id}: retention failed: {exc}")

        for candidate in plan.generations:
            try:
                quarantine = candidate.root / ".retention_quarantine" / "generations"
                recovered_files, recovered_bytes = self._cleanup_quarantine(quarantine)
                removed_files += recovered_files
                removed_bytes += recovered_bytes
                deleted_files, deleted_bytes = self._quarantine_and_delete(
                    candidate.path,
                    quarantine_root=quarantine,
                    identifier=candidate.generation_id,
                    failure_injector=failure_injector,
                )
                removed_files += deleted_files
                removed_bytes += deleted_bytes
            except Exception as exc:
                if failure_injector is not None:
                    raise
                errors.append(
                    f"{candidate.generation_id}: generation retention failed: {exc}"
                )

        for candidate in plan.cas_objects:
            try:
                quarantine = candidate.root / ".retention_quarantine" / "objects"
                recovered_files, recovered_bytes = self._cleanup_quarantine(quarantine)
                removed_files += recovered_files
                removed_bytes += recovered_bytes
                deleted_files, deleted_bytes = self._quarantine_and_delete(
                    candidate.path,
                    quarantine_root=quarantine,
                    identifier=candidate.path.name,
                    failure_injector=failure_injector,
                )
                removed_files += deleted_files
                removed_bytes += deleted_bytes
            except Exception as exc:
                if failure_injector is not None:
                    raise
                errors.append(f"{candidate.path}: CAS retention failed: {exc}")

        for candidate in plan.receipts:
            try:
                quarantine = candidate.root / ".retention_quarantine"
                recovered_files, recovered_bytes = self._cleanup_quarantine(quarantine)
                removed_files += recovered_files
                removed_bytes += recovered_bytes
                deleted_files, deleted_bytes = self._quarantine_and_delete(
                    candidate.path,
                    quarantine_root=quarantine,
                    identifier=candidate.path.stem,
                    failure_injector=failure_injector,
                )
                removed_files += deleted_files
                removed_bytes += deleted_bytes
                try:
                    candidate.path.parent.rmdir()
                except OSError:
                    pass
            except Exception as exc:
                if failure_injector is not None:
                    raise
                errors.append(f"{candidate.path}: receipt retention failed: {exc}")

        for root in plan.absent_generation_roots:
            try:
                self.control_store.forget_generation_root(root)
            except Exception as exc:
                errors.append(f"{root}: generation root registry cleanup failed: {exc}")
        return RetentionReport(
            dry_run=False,
            generated_at=plan.report.generated_at,
            removed_files=removed_files,
            removed_bytes=removed_bytes,
            removed_delivery_rows=removed_delivery_rows,
            items=plan.report.items,
            protected_counts=plan.report.protected_counts,
            errors=tuple(errors),
        )


def retention_policy_from_settings(settings_manager: Any = None) -> RetentionPolicy:
    from ide_interaction.settings_access import IDE_SETTINGS

    def limit(key: str) -> int:
        return int(IDE_SETTINGS.load(
            settings_manager, key=key, context="agent_handoff.retention", raise_on_error=True,
        ))

    return RetentionPolicy(
        settled_age_days=limit("agent_handoff.retention_settled_age_days"),
        max_settled_deliveries_per_workspace=limit("agent_handoff.retention_max_deliveries_per_workspace"),
        max_workspace_bytes=limit("agent_handoff.retention_max_workspace_mib") * 1024 * 1024,
        generation_age_days=limit("agent_handoff.retention_generation_age_days"),
        max_generations_per_project=limit("agent_handoff.retention_max_generations_per_project"),
    )


def schedule_background_retention(
    *,
    policy: RetentionPolicy,
    control_store: ControlStore,
) -> bool:
    """Schedule at most one daily, non-blocking retention pass."""

    global _BACKGROUND_RUNNING
    marker = Path(
        get_runtime_file(
            "runtime",
            "agent_handoff",
            "v2",
            "retention_last_run.json",
        )
    )
    try:
        if marker.is_file():
            payload = _bounded_regular_json(
                marker,
                limit=16 * 1024,
                label="retention background marker",
            )
            last_run = _parse_time(payload.get("completed_at"))
            if (_utc_now() - last_run).total_seconds() < (_BACKGROUND_INTERVAL_SECONDS):
                return False
    except Exception:
        # The marker is only a throttle.  A malformed bounded regular marker
        # must not disable maintenance forever; unsafe path types still fail
        # closed and leave the application operational.
        try:
            info = marker.lstat()
            if (
                not stat.S_ISREG(info.st_mode)
                or stat.S_ISLNK(info.st_mode)
                or _is_reparse(info)
                or info.st_size > 16 * 1024
            ):
                return False
            marker.unlink()
        except Exception:
            return False
    with _BACKGROUND_LOCK:
        if _BACKGROUND_RUNNING:
            return False
        _BACKGROUND_RUNNING = True

    def worker() -> None:
        global _BACKGROUND_RUNNING
        try:
            manager = AgentHandoffRetentionManager(
                control_store=control_store,
                policy=policy,
            )
            preview = manager.run(dry_run=True)
            result = (
                manager.run(dry_run=False) if preview.candidate_count > 0 else preview
            )
            marker.parent.mkdir(parents=True, exist_ok=True)
            serialized = (
                json.dumps(
                    {
                        "completed_at": _utc_now().isoformat().replace("+00:00", "Z"),
                        "candidate_count": preview.candidate_count,
                        "removed_bytes": result.removed_bytes,
                        "errors": len(result.errors),
                    },
                    ensure_ascii=False,
                    sort_keys=True,
                )
                + "\n"
            ).encode("utf-8")
            descriptor, raw_temp = tempfile.mkstemp(
                prefix=".w-",
                dir=str(marker.parent),
            )
            temporary = Path(raw_temp)
            try:
                with os.fdopen(descriptor, "wb") as stream:
                    stream.write(serialized)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(
                    _extended_windows_path(temporary),
                    _extended_windows_path(marker),
                )
            finally:
                try:
                    os.unlink(_extended_windows_path(temporary))
                except FileNotFoundError:
                    pass
        finally:
            with _BACKGROUND_LOCK:
                _BACKGROUND_RUNNING = False

    threading.Thread(
        target=worker,
        name="screph-agent-handoff-retention",
        daemon=True,
    ).start()
    return True


__all__ = [
    "AgentHandoffRetentionManager",
    "RetentionItem",
    "RetentionPolicy",
    "RetentionReport",
    "retention_policy_from_settings",
    "schedule_background_retention",
]
