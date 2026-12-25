"""Expose image-view recipes and their dependency closure to project consumers."""

from pathlib import Path

from project_core.serialization import parse_canonical_json_bytes
from project_core.storage import ArtifactStore
from screen_selector.cv.image_artifacts.contracts import MIME, MAX_DESCRIPTOR_BYTES
from screen_selector.cv.image_artifacts.reader import is_image_view
from screen_selector.cv.image_artifacts.writer import image_dependency_closure


def extend_image_asset_inventory(
    assets: list[dict], *, project_dir: str, artifact_root_rel: str
) -> None:
    if not project_dir or not artifact_root_rel:
        return
    project = Path(project_dir).absolute()
    root = (project / artifact_root_rel).resolve()
    if not root.is_relative_to(project):
        raise ValueError("Image artifact inventory root escapes the project")
    store = ArtifactStore(root)
    seen = {(a.get("owner"), a.get("artifact_ref")) for a in assets}
    for asset in tuple(assets):
        ref = str(asset.get("artifact_ref") or "")
        if not is_image_view(ref):
            continue
        path = store.resolve_ref(ref)
        expected = str(asset.get("sha256") or "").removeprefix("sha256:")
        closure = image_dependency_closure(
            path, expected_sha256="sha256:" + expected if expected else ""
        )
        asset["image_view"] = parse_canonical_json_bytes(
            store.read_bytes(ref, max_bytes=MAX_DESCRIPTOR_BYTES)
        )
        for dependency, digest in closure.items():
            dependency_ref = dependency.relative_to(root).as_posix()
            identity = (asset.get("owner"), dependency_ref)
            if identity in seen:
                continue
            seen.add(identity)
            assets.append(
                {
                    "owner": asset.get("owner", ""),
                    "kind": "image_dependency",
                    "role": "image_dependency",
                    "artifact_ref": dependency_ref,
                    "path": f"{artifact_root_rel}/{dependency_ref}",
                    "mime": MIME if is_image_view(dependency) else "image/png",
                    "sha256": digest.removeprefix("sha256:"),
                }
            )


def retained_project_image_refs(
    *,
    snapshot: dict,
    elements: dict,
    features: dict,
    deleted_element_id: str,
    project_dir: str,
    artifact_root_rel: str,
) -> set[str]:
    """Protect non-CV and live consumers when the CV owner prunes its aggregate."""
    if not project_dir or not artifact_root_rel:
        return set()
    root = (Path(project_dir) / artifact_root_rel).absolute()
    refs: set[str] = set()

    def visit(value, key=""):
        if isinstance(value, dict):
            for child_key, child in value.items():
                visit(child, str(child_key))
        elif isinstance(value, (tuple, list)):
            for child in value:
                visit(child, key)
        elif isinstance(value, str) and (
            key in {"ref", "path"} or key.endswith(("_ref", "_path"))
        ):
            candidate = value.replace("\\", "/")
            if Path(candidate).is_absolute():
                try:
                    candidate = Path(candidate).relative_to(root).as_posix()
                except ValueError:
                    return
            prefix = artifact_root_rel.replace("\\", "/").rstrip("/") + "/"
            if candidate.startswith(prefix):
                candidate = candidate[len(prefix) :]
            if candidate.startswith("image_objects/"):
                from project_core.paths import validate_artifact_ref

                refs.add(validate_artifact_ref(candidate))

    for element in snapshot.get("gui_elements", []):
        if str(element.get("id")) != deleted_element_id:
            visit(element.get("image_series", []))
    # Diagnostic write reports are intentionally excluded: they describe past
    # writes and do not constitute a current material consumer.
    for section in ("source_images", "image_features", "regions"):
        visit(snapshot.get(section, {}))
    for element in elements.values():
        if str(getattr(element, "id", "")) == deleted_element_id:
            continue
        for entry in getattr(element, "image_series", ()):
            visit(
                {
                    "image_path": getattr(entry, "image_path", ""),
                    "assets": getattr(entry, "assets", ()),
                    "cv_metadata": getattr(entry, "cv_metadata", {}),
                }
            )
    for feature in features.values():
        visit(getattr(feature, "assets", ()))
    return refs
