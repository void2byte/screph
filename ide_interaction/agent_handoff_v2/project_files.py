"""Owner-issued original project references and explicit copy mode."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .errors import InvalidContractError, ResourceOutOfRootError


def project_file_contract(policy=None) -> dict[str, Any]:
    from .project_file_policy import normalize_project_file_policy
    return {"policy": normalize_project_file_policy(policy if policy is not None else {"copy_categories": []}), "roots": [], "refs": {}}


def validate_project_files(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict) or set(value) != {"policy", "roots", "refs"}:
        raise InvalidContractError("invalid project file contract")
    from .project_file_policy import normalize_project_file_policy
    policy = normalize_project_file_policy(value["policy"])
    roots, refs = value["roots"], value["refs"]
    if (not isinstance(roots, list) or not isinstance(refs, dict)
            or any(not isinstance(root, str) or not Path(root).is_absolute() for root in roots)
            or len(roots) != len(set(roots))):
        raise InvalidContractError("invalid original project roots")
    if "project_document" not in policy["copy_categories"] and "canonical" not in refs:
        raise InvalidContractError("original project document requires the canonical source")
    for key, record in refs.items():
        if (not isinstance(key, str) or not isinstance(record, dict)
                or set(record) != {"root", "ref"}
                or type(record["root"]) is not int or not 0 <= record["root"] < len(roots)):
            raise InvalidContractError("invalid original project reference")
        ref = record["ref"]
        if (not isinstance(ref, str) or not ref or "\\" in ref or ":" in ref
                or Path(ref).is_absolute() or any(part in {".", "..", ""} for part in ref.split("/"))):
            raise ResourceOutOfRootError("unsafe original project reference")
    return {"policy": policy, "roots": list(roots),
            "refs": {key: dict(record) for key, record in refs.items()}}


def add_original_reference(contract: dict[str, Any], key: str, path: Path) -> None:
    from screen_selector.selector.persistence.project_location import safe_project_path
    source = safe_project_path(path)
    if not source.is_file():
        raise InvalidContractError("original project file is unavailable")
    roots = contract["roots"]
    matches = [(index, Path(root)) for index, root in enumerate(roots) if source.is_relative_to(Path(root))]
    if matches:
        index, root = matches[0]
    else:
        root = source.parent
        index = len(roots)
        roots.append(str(root))
    contract["refs"][key] = {"root": index, "ref": source.relative_to(root).as_posix()}


def resolve_original_reference(contract: dict[str, Any], key: str) -> Path:
    from screen_selector.selector.persistence.project_location import safe_project_path
    value = validate_project_files(contract)
    record = value["refs"].get(key)
    if record is None:
        raise ResourceOutOfRootError("original project reference was not issued")
    root = safe_project_path(value["roots"][record["root"]])
    source = safe_project_path(root / record["ref"])
    if not source.is_relative_to(root) or not source.is_file():
        raise ResourceOutOfRootError("original project reference escapes its owner root")
    return source


def resolve_delivery_ref(root: Path, ref: str, project_files: dict[str, Any]) -> Path:
    if ref.startswith("sources/"):
        return resolve_original_reference(project_files, ref.removeprefix("sources/"))
    from .adapters.bundle_io import _secure_file_within
    relative = Path(ref)
    if relative.is_absolute() or relative.drive or ".." in relative.parts or "\\" in ref:
        raise ResourceOutOfRootError("unsafe delivery reference")
    return _secure_file_within(root, root / relative, label="delivery reference")


def resolve_transport_project_ref(transport_path: Path, transport: dict[str, Any], ref: str) -> Path:
    """Resolve one validated transport alias through its digest-bound manifest."""
    import hashlib
    import json
    from .adapters.bundle_io import _read_bounded_regular
    from .contracts import GenerationManifest
    from .errors import ManifestHashMismatchError
    root = Path(transport_path).parent
    manifest_path = resolve_delivery_ref(root, "generation_manifest.json", project_file_contract())
    data = _read_bounded_regular(manifest_path, limit=4 * 1024 * 1024, label="generation manifest")
    if "sha256:" + hashlib.sha256(data).hexdigest() != transport["manifest_sha256_bytes"]:
        raise ManifestHashMismatchError("delivery manifest changed while resolving project files")
    manifest = GenerationManifest.from_dict(json.loads(data))
    if manifest.project_files["policy"] != transport["project_file_policy"]:
        raise InvalidContractError("project file policies disagree")
    return resolve_delivery_ref(root, ref, transport["project_files"])


class ProjectFileView:
    """Resolve canonical-relative resources to the selected originals or copies.

    from_delivery validates the admission baseline; open_current validates
    control identity and reads current selected mutable files. This is not a
    synthetic project JSON and never silently resolves an unknown file.
    """

    @classmethod
    def from_delivery(cls, transport_path: Path, workspace: Path) -> "ProjectFileView":
        return cls._open(transport_path, workspace, validate_project_baseline=True)

    @classmethod
    def open_current(cls, transport_path: Path, workspace: Path) -> "ProjectFileView":
        """Open editable selected files while retaining control and path checks."""
        return cls._open(transport_path, workspace, validate_project_baseline=False)

    @classmethod
    def _open(cls, transport_path: Path, workspace: Path, *, validate_project_baseline: bool) -> "ProjectFileView":
        import json
        from .adapters.materialization import load_and_validate_delivery_bundle
        from .adapters.bundle_io import _read_bounded_regular
        from .contracts import GenerationManifest
        transport, _task, _attachments = load_and_validate_delivery_bundle(
            transport_path=Path(transport_path), workspace=Path(workspace),
            validate_project_baseline=validate_project_baseline)
        import hashlib
        manifest_bytes = _read_bounded_regular(
            Path(transport_path).parent / "generation_manifest.json", limit=4 * 1024 * 1024,
            label="project view manifest")
        if "sha256:" + hashlib.sha256(manifest_bytes).hexdigest() != transport["manifest_sha256_bytes"]:
            raise InvalidContractError("project view manifest changed during opening")
        manifest = GenerationManifest.from_dict(json.loads(manifest_bytes))
        view = cls()
        view.transport_path = Path(transport_path)
        view.workspace = Path(workspace)
        view.project_file_policy = manifest.project_files["policy"]
        view.canonical_path = resolve_delivery_ref(view.transport_path.parent,
            transport["documents"]["canonical_ref"], transport["project_files"])
        view._paths = {}
        view._refs = {}
        by_id = {resource["resource_id"]: resource for resource in transport["resources"]}
        for resource in manifest.resources:
            if not resource.project_ref:
                continue
            ref = by_id[resource.resource_id]["path_ref"]
            selected = resolve_delivery_ref(view.transport_path.parent, ref, transport["project_files"])
            previous = view._paths.get(resource.project_ref)
            if previous is not None and previous != selected:
                raise InvalidContractError("one project reference has conflicting copy selections")
            view._paths[resource.project_ref] = selected
            view._refs[resource.project_ref] = ref
        for resource in transport["resources"]:
            logical = resource.get("project_ref")
            if logical:
                selected = resolve_delivery_ref(view.transport_path.parent, resource["path_ref"], transport["project_files"])
                if logical in view._paths and view._paths[logical] != selected:
                    raise InvalidContractError("delivery source has conflicting project selection")
                view._paths[logical] = selected
                view._refs[logical] = resource["path_ref"]
        view._project_files = transport["project_files"]
        view._artifact_root = str(view.read_canonical().get("artifact_root") or "")
        return view

    def read_canonical(self) -> dict[str, Any]:
        from .snapshot.publisher import CanonicalProjectRevision
        return CanonicalProjectRevision.capture(self.canonical_path).payload

    def resolve_project_ref(self, ref: str) -> Path:
        if (not isinstance(ref, str) or not ref or "\\" in ref or ":" in ref
                or Path(ref).is_absolute() or any(part in {"..", ".", ""} for part in ref.split("/"))):
            raise ResourceOutOfRootError("project view requires a portable project reference")
        candidates = (ref, self._artifact_root + "/" + ref) if self._artifact_root else (ref,)
        for candidate in candidates:
            if candidate in self._refs:
                return resolve_delivery_ref(self.transport_path.parent, self._refs[candidate], self._project_files)
        raise ResourceOutOfRootError("project reference was not included in this file view; prepare a fresh handoff")


def delivery_file_plan(published, delivery_resources, bundle_root: Path):
    """One owner plan for task grants and physical delivery destinations."""
    import copy
    from .project_file_policy import project_resource_category
    contract = copy.deepcopy(published.manifest.project_files)
    refs = {}
    originals = contract["refs"]
    for resource in published.manifest.resources:
        if resource.resource_id in originals:
            refs[resource.resource_id] = "sources/" + resource.resource_id
        elif resource.project_ref:
            refs[resource.resource_id] = "project/" + resource.project_ref
        else:
            refs[resource.resource_id] = "resources/" + resource.resource_id + (Path(resource.object_ref).suffix or ".bin")
    for resource in delivery_resources:
        if resource.source_path is not None and project_resource_category(resource.semantic_role, resource.media_type) not in contract["policy"]["copy_categories"]:
            add_original_reference(contract, resource.resource_id, resource.source_path)
            refs[resource.resource_id] = "sources/" + resource.resource_id
        elif resource.project_ref:
            refs[resource.resource_id] = "project/" + resource.project_ref
        else:
            suffix = Path(resource.original_name).suffix
            if not suffix or len(suffix) > 16 or not suffix[1:].isalnum():
                suffix = ".bin"
            refs[resource.resource_id] = "resources/" + resource.resource_id + suffix.lower()
    canonical_ref = "sources/canonical" if "canonical" in originals else "canonical.json"
    selected = set()
    # Generated context is control metadata; only genuine project source files
    # and their chosen working copies confer file-edit authority.
    mutable_refs = [canonical_ref, *(refs[item.resource_id] for item in published.manifest.resources if item.project_ref or not refs[item.resource_id].startswith("sources/") and item.semantic_role == "authoring_guide"),
                    *(refs[item.resource_id] for item in delivery_resources if item.source_path is not None and ((item.project_ref and not item.semantic_role.startswith("ml_model_")) or not refs[item.resource_id].startswith("sources/")))]
    for ref in mutable_refs:
        selected.add(str(resolve_original_reference(contract, ref.removeprefix("sources/"))) if ref.startswith("sources/") else str(bundle_root / ref))
    return contract, refs, tuple(sorted(selected))
