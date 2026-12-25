"""On-demand acquisition of one declared hash-locked optional runtime.

The package lock and managed asset catalog remain the only pin owners. Planning
performs local reads only; network access belongs to a retained install operation.
"""
from __future__ import annotations

from dataclasses import replace
import hashlib
import json
from pathlib import Path
import re
import shutil
import stat
from urllib.parse import quote
from uuid import uuid4

from packaging.tags import compatible_tags, cpython_tags
from packaging.utils import canonicalize_name, parse_wheel_filename

from utils.app_paths import get_resource_file, get_runtime_data_dir
from runtime.pack_catalog import WINDOWS_CPYTHON_312_CPU_TARGET
from .hash_locks import iter_logical_requirement_lines
from .pinned_acquisition_download import (
    PinnedAcquisitionError, fetch_metadata, transfer, validate_url,
)

_COMPONENTS = frozenset({"ocr.neural.runtime"})
_ASSET_HOSTS = ("www.modelscope.cn", "cdn-lfs-cn-1.modelscope.cn")
_WHEEL_HOSTS = ("files.pythonhosted.org",)
_MAX_WHEEL = 128 * 1024 * 1024
_MAX_ASSET = 128 * 1024 * 1024
_MAX_TOTAL = 512 * 1024 * 1024
_PIN = re.compile(r"([A-Za-z0-9][A-Za-z0-9_.-]*)==([^\s;]+)\s+--hash=sha256:([a-f0-9]{64})")
_DEFERRED = ("local_wheelhouse_missing", "local_asset_missing")
_TAGS = frozenset(cpython_tags((3, 12), ["cp312"], ["win_amd64"])) | frozenset(
    compatible_tags((3, 12), "cp312", ["win_amd64"]))


def supports_acquisition(component_id: str) -> bool:
    return component_id in _COMPONENTS


def _plain(path):
    """Reject links/reparse points throughout the cache/resource path."""
    path = Path(path).absolute()
    for part in (path, *path.parents):
        if part.exists() or part.is_symlink():
            info = part.lstat()
            if (stat.S_ISLNK(info.st_mode)
                    or getattr(info, "st_file_attributes", 0) & 0x400):
                raise PinnedAcquisitionError("acquisition_path_unsafe")
    return path


def _digest(path):
    digest = hashlib.sha256()
    with _plain(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _wheel_identity(filename, package):
    try:
        name, version, _build, tags = parse_wheel_filename(filename)
    except ValueError:
        return False
    return (name == package["name"] and str(version) == package["version"]
            and bool(tags & _TAGS) and Path(filename).name == filename)


def _cache_ready(plan):
    root = _plain(plan["cache_path"])
    if not root.exists():
        return False
    try:
        index = root / "receipt.json"
        if index.stat().st_size > 65536:
            raise ValueError("receipt too large")
        receipt = json.loads(_plain(index).read_text(encoding="utf-8"))
        if receipt["identity_sha256"] != plan["identity_sha256"]:
            raise ValueError("identity differs")
        wheels = receipt["wheels"]
        if set(wheels) != {p["name"] for p in plan["packages"]}:
            raise ValueError("wheel set differs")
        total = 0
        for package in plan["packages"]:
            filename = wheels[package["name"]]
            if not isinstance(filename, str) or not _wheel_identity(filename, package):
                raise ValueError("wheel identity differs")
            path = root / "wheelhouse" / filename
            total += path.stat().st_size
            if path.stat().st_size > _MAX_WHEEL or _digest(path) != package["sha256"]:
                raise ValueError("wheel digest differs")
        if {p.name for p in (root / "wheelhouse").iterdir()} != set(wheels.values()):
            raise ValueError("unexpected wheelhouse entries")
        lock = root / "requirements.lock.txt"
        if lock.stat().st_size > 256 * 1024 or _digest(lock) != plan["lock_sha256"]:
            raise ValueError("lock differs")
        for asset in plan["assets"]:
            path = root / "assets" / asset["filename"]
            total += path.stat().st_size
            if path.stat().st_size != asset["size_bytes"] or _digest(path) != asset["sha256"]:
                raise ValueError("asset digest differs")
        if {p.name for p in (root / "assets").iterdir()} != {a["filename"] for a in plan["assets"]}:
            raise ValueError("unexpected asset entries")
        if total > _MAX_TOTAL:
            raise ValueError("payload too large")
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise PinnedAcquisitionError("acquisition_cache_invalid") from error
    return True


def _source_ready(target, packages):
    wheelhouse = _plain(get_resource_file(*target.requirement.wheelhouse_path_parts))
    if not wheelhouse.is_dir():
        return False
    paths = tuple(wheelhouse.glob("*.whl"))
    if len(paths) != len(packages):
        return False
    for package in packages:
        matches = [p for p in paths if _wheel_identity(p.name, package)]
        if (len(matches) != 1 or matches[0].stat().st_size > _MAX_WHEEL
                or _digest(matches[0]) != package["sha256"]):
            return False
    return all(spec.resolve_archive().is_file()
               and spec.resolve_archive().stat().st_size == spec.size_bytes
               and _digest(spec.resolve_archive()) == spec.sha256
               for spec in target.requirement.managed_assets)


def acquisition_plan(target) -> dict | None:
    """Return a bounded local plan. Unknown components have no acquisition route."""
    if not supports_acquisition(target.component_id):
        return None
    pack = target.requirement.pack_target
    if pack != WINDOWS_CPYTHON_312_CPU_TARGET:
        raise PinnedAcquisitionError("acquisition_target_unsupported")
    lock = _plain(get_resource_file(*target.requirement.lockfile_path_parts))
    if not lock.is_file():
        raise PinnedAcquisitionError("local_lockfile_missing")
    if lock.stat().st_size > 256 * 1024:
        raise PinnedAcquisitionError("acquisition_lock_invalid")
    raw = lock.read_bytes()
    packages = []
    for _line, logical in iter_logical_requirement_lines(raw.decode("utf-8")):
        match = _PIN.fullmatch(logical)
        if match is None:
            raise PinnedAcquisitionError("acquisition_lock_invalid")
        name, version, digest = match.groups()
        packages.append(dict(name=canonicalize_name(name), version=version, sha256=digest))
    if not packages or len(packages) > 64 or len({p["name"] for p in packages}) != len(packages):
        raise PinnedAcquisitionError("acquisition_lock_invalid")
    assets = []
    for spec in target.requirement.managed_assets:
        if (not spec.is_pinned or spec.kind != "file" or spec.component_id != target.component_id
                or Path(spec.filename).name != spec.filename or spec.size_bytes > _MAX_ASSET
                or not re.fullmatch(r"[a-f0-9]{64}", spec.sha256)):
            raise PinnedAcquisitionError("acquisition_asset_invalid")
        validate_url(spec.source_url, _ASSET_HOSTS)
        assets.append(dict(id=spec.id, filename=spec.filename, url=spec.source_url,
                           size_bytes=spec.size_bytes, sha256=spec.sha256))
    if (not assets or len(assets) > 16 or len({a["filename"] for a in assets}) != len(assets)
            or sum(a["size_bytes"] for a in assets) > _MAX_TOTAL):
        raise PinnedAcquisitionError("acquisition_asset_invalid")
    pins = dict(component_id=target.component_id, packages=packages, assets=assets,
                lock_sha256=hashlib.sha256(raw).hexdigest(), format="screph.pinned-acquisition.v1")
    identity = hashlib.sha256(json.dumps(pins, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    root = get_runtime_data_dir() / "runtime/dependencies/pinned_payloads" / target.component_id / identity
    plan = {**pins, "identity_sha256": identity, "lock_path": str(lock), "cache_path": str(root),
            "source_policy": {"metadata_hosts": ["pypi.org"], "wheel_hosts": list(_WHEEL_HOSTS),
                              "asset_hosts": list(_ASSET_HOSTS)}, "deferred_issue_codes": list(_DEFERRED)}
    plan["cache_ready"] = _cache_ready(plan)
    plan["packaged_payload_ready"] = _source_ready(target, packages)
    plan["network_required"] = not (plan["cache_ready"] or plan["packaged_payload_ready"])
    return plan


def acquisition_preview_issues(target, issues):
    """Defer only absent downloadable bytes, never corrupt or missing pins."""
    plan = acquisition_plan(target)
    if plan is None:
        return tuple(issues)
    return tuple(issue for issue in issues if not (
        issue.get("component_id") == target.component_id and issue.get("code") in _DEFERRED))


def _select_wheel(package, checkpoint):
    url = f"https://pypi.org/pypi/{quote(package['name'], safe='')}/{quote(package['version'], safe='')}/json"
    payload = fetch_metadata(url, checkpoint=checkpoint)
    entries = payload.get("urls")
    if not isinstance(entries, list) or len(entries) > 512:
        raise PinnedAcquisitionError("acquisition_metadata_invalid")
    found = []
    for entry in entries:
        if (isinstance(entry, dict) and entry.get("packagetype") == "bdist_wheel"
                and isinstance(entry.get("filename"), str) and _wheel_identity(entry["filename"], package)
                and isinstance(entry.get("digests"), dict)
                and entry["digests"].get("sha256") == package["sha256"]
                and type(entry.get("size")) is int and 0 < entry["size"] <= _MAX_WHEEL):
            validate_url(entry.get("url", ""), _WHEEL_HOSTS)
            found.append(entry)
    if len(found) != 1:
        raise PinnedAcquisitionError("acquisition_pinned_wheel_unavailable")
    return found[0]


def acquire_target_payload(target, *, operation):
    """Acquire on an admitted install worker and bind its verified cache paths."""
    plan = acquisition_plan(target)
    if plan is None:
        return target
    operation.revalidate_destination()
    if plan["packaged_payload_ready"]:
        return target
    root = _plain(plan["cache_path"])
    if not plan["cache_ready"]:
        root.parent.mkdir(parents=True, exist_ok=True)
        staging = root.with_name(f".{root.name}.{uuid4().hex}.part")
        staging.mkdir()
        created = staging.stat()
        def cleanup(path):
            operation.revalidate_destination(check_stop=False)
            if not path.exists() and not path.is_symlink():
                return
            checked = _plain(path)
            identity = checked.lstat()
            if (checked != staging or checked.parent != _plain(root.parent)
                    or not stat.S_ISDIR(identity.st_mode)
                    or (identity.st_dev, identity.st_ino) != (created.st_dev, created.st_ino)):
                raise PinnedAcquisitionError("install_staging_identity_changed")
            shutil.rmtree(checked)
        operation.retain_path(staging, cleanup=cleanup)
        try:
            (staging / "wheelhouse").mkdir()
            (staging / "assets").mkdir()
            wheels, total = {}, 0
            for package in plan["packages"]:
                operation.revalidate_destination()
                selected = _select_wheel(package, operation.checkpoint)
                total += selected["size"]
                if total + sum(a["size_bytes"] for a in plan["assets"]) > _MAX_TOTAL:
                    raise PinnedAcquisitionError("acquisition_size_limit")
                transfer(selected["url"], hosts=_WHEEL_HOSTS, maximum=_MAX_WHEEL,
                         checkpoint=operation.checkpoint, destination=staging / "wheelhouse" / selected["filename"],
                         size=selected["size"], sha256=package["sha256"])
                wheels[package["name"]] = selected["filename"]
            for asset in plan["assets"]:
                operation.revalidate_destination()
                transfer(asset["url"], hosts=_ASSET_HOSTS, maximum=asset["size_bytes"],
                         checkpoint=operation.checkpoint, destination=staging / "assets" / asset["filename"],
                         size=asset["size_bytes"], sha256=asset["sha256"])
            lock = Path(plan["lock_path"])
            if _digest(lock) != plan["lock_sha256"]:
                raise PinnedAcquisitionError("acquisition_inputs_changed")
            shutil.copyfile(lock, staging / "requirements.lock.txt")
            (staging / "receipt.json").write_text(json.dumps(
                {"identity_sha256": plan["identity_sha256"], "wheels": wheels}), encoding="utf-8")
            _cache_ready({**plan, "cache_path": str(staging)})
            current = acquisition_plan(target)
            if current["identity_sha256"] != plan["identity_sha256"]:
                raise PinnedAcquisitionError("acquisition_inputs_changed")
            operation.revalidate_destination()
            _plain(root)
            staging.rename(root)
        finally:
            operation.release_path(staging)
    assets = tuple(replace(spec, resource_path_parts=(str(root / "assets" / spec.filename),))
                   for spec in target.requirement.managed_assets)
    return replace(target, requirement=replace(target.requirement,
        wheelhouse_path_parts=(str(root / "wheelhouse"),),
        lockfile_path_parts=(str(root / "requirements.lock.txt"),), managed_assets=assets))
