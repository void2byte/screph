"""Read-only validation and asset resolution for GUI automation projects."""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any, Mapping, Optional

from PIL import Image

from schemas.project_validation import (
    CANONICAL_PROJECT_JSON_ROLE,
    CANONICAL_PROJECT_SCHEMA_URI,
    CANONICAL_PROJECT_SCHEMA_VERSION,
    validate_canonical_project_schema,
)

_IDENTITY_FIELDS = ("$schema", "json_role", "schema_version")
_RESULT_DESCRIPTOR_ROLE = "result_project"
_TEMPLATE_ROLES = frozenset(
    {
        "automation_template",
        "element_crop",
        "gui_template",
        "template",
    }
)


class GuiProjectValidationError(ValueError):
    """A project cannot be safely materialized for GUI automation."""


@dataclass(frozen=True, slots=True)
class GuiProjectIssue:
    severity: str
    code: str
    path: str
    message: str

    def render(self) -> str:
        return f"{self.path}: {self.message}" if self.path else self.message


@dataclass(frozen=True, slots=True)
class GuiTemplateAsset:
    element_id: str
    variant_index: int
    relative_path: str
    resolved_path: Path
    sha256: str
    width: int
    height: int
    mime: str
    role: str
    stale: bool
    primary: bool
    selected: bool = False

    def diagnostics(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["resolved_path"] = os.fspath(self.resolved_path)
        return payload


@dataclass(frozen=True, slots=True)
class GuiProjectDocument:
    path: Path
    payload: Mapping[str, Any]
    sha256: str


@dataclass(frozen=True, slots=True)
class GuiProjectValidationReport:
    project_path: Path
    document_profile: str
    project_sha256: str
    assets: tuple[GuiTemplateAsset, ...]
    issues: tuple[GuiProjectIssue, ...]

    @property
    def errors(self) -> tuple[GuiProjectIssue, ...]:
        return tuple(issue for issue in self.issues if issue.severity == "error")

    @property
    def warnings(self) -> tuple[GuiProjectIssue, ...]:
        return tuple(issue for issue in self.issues if issue.severity == "warning")

    @property
    def ok(self) -> bool:
        return not self.errors

    def require_valid(self) -> None:
        if self.ok:
            return
        rendered = "; ".join(issue.render() for issue in self.errors[:10])
        if len(self.errors) > 10:
            rendered += f"; ... and {len(self.errors) - 10} more"
        raise GuiProjectValidationError(rendered)

    def assets_for_element(
        self,
        element_id: str,
    ) -> tuple[GuiTemplateAsset, ...]:
        return tuple(asset for asset in self.assets if asset.element_id == element_id)

    def selected_asset(
        self,
        element_id: str,
    ) -> Optional[GuiTemplateAsset]:
        return next(
            (
                asset
                for asset in self.assets
                if asset.element_id == element_id and asset.selected
            ),
            None,
        )

    def diagnostics(self) -> dict[str, Any]:
        return {
            "project_path": os.fspath(self.project_path),
            "document_profile": self.document_profile,
            "project_sha256": self.project_sha256,
            "assets": tuple(asset.diagnostics() for asset in self.assets),
            "warnings": tuple(issue.render() for issue in self.warnings),
        }


def read_gui_project_document(path: Path) -> GuiProjectDocument:
    """Read the canonical project, also through the descriptor in the result root.

    A saved result keeps the canonical project in its source folder; the JSON next to
    the delivered ``main.py`` only refers to it. ``GuiProjectDocument.path`` is always
    the canonical file, so templates and the project identity belong to it.
    """
    document = _read_json_document(path)
    if document.payload.get("json_role") != _RESULT_DESCRIPTOR_ROLE:
        return document
    from screen_selector.selector.persistence.project_location import resolve_project_location

    try:
        canonical = resolve_project_location(document.path).canonical_path
    except (OSError, ValueError) as exc:
        raise GuiProjectValidationError(
            f"cannot open the project of result descriptor {document.path}: {exc}"
        ) from exc
    return _read_json_document(canonical)


def script_project_files(script_path: Path) -> tuple[Path, ...]:
    """Project files that belong to a script: the file itself or its neighbours by role."""
    path = Path(script_path)
    if path.suffix.casefold() == ".json":
        return (path,)
    projects = []
    for candidate in sorted(path.parent.glob("*.json")):
        try:
            role = _read_json_document(candidate).payload.get("json_role")
        except GuiProjectValidationError:
            continue
        if role in {CANONICAL_PROJECT_JSON_ROLE, _RESULT_DESCRIPTOR_ROLE}:
            projects.append(candidate)
    return tuple(projects)


def _read_json_document(path: Path) -> GuiProjectDocument:
    try:
        resolved_path = Path(path).expanduser().resolve(strict=True)
        raw_bytes = resolved_path.read_bytes()
    except (OSError, RuntimeError) as exc:
        raise GuiProjectValidationError(
            f"cannot read GUI project {path}: {exc}"
        ) from exc
    try:
        payload = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise GuiProjectValidationError(
            f"cannot decode GUI project {resolved_path}: {exc}"
        ) from exc
    if not isinstance(payload, dict):
        raise GuiProjectValidationError(
            "GUI project document must contain a JSON object"
        )
    return GuiProjectDocument(
        path=resolved_path,
        payload=payload,
        sha256=hashlib.sha256(raw_bytes).hexdigest(),
    )


def _issue(
    issues: list[GuiProjectIssue],
    *,
    severity: str,
    code: str,
    path: str,
    message: str,
) -> None:
    issues.append(
        GuiProjectIssue(
            severity=severity,
            code=code,
            path=path,
            message=message,
        )
    )


def _document_profile(
    payload: Mapping[str, Any],
    issues: list[GuiProjectIssue],
) -> str:
    present_identity = {field for field in _IDENTITY_FIELDS if field in payload}
    if not present_identity:
        _issue(
            issues,
            severity="warning",
            code="legacy_project_identity",
            path="$",
            message=(
                "legacy GUI projection has no schema identity; migrate it to "
                "the canonical project contract"
            ),
        )
        return "legacy_gui_projection"

    expected = {
        "$schema": CANONICAL_PROJECT_SCHEMA_URI,
        "json_role": CANONICAL_PROJECT_JSON_ROLE,
        "schema_version": CANONICAL_PROJECT_SCHEMA_VERSION,
    }
    for field, expected_value in expected.items():
        actual = payload.get(field)
        if actual != expected_value:
            _issue(
                issues,
                severity="error",
                code=f"unexpected_{field.lstrip('$')}",
                path=f"$.{field}",
                message=f"expected {expected_value!r}, got {actual!r}",
            )
    for message in validate_canonical_project_schema(payload):
        _issue(
            issues,
            severity="error",
            code="canonical_schema_validation",
            path="$",
            message=message,
        )
    return f"canonical_project_{CANONICAL_PROJECT_SCHEMA_VERSION}"


def _normalize_digest(value: Any) -> Optional[str]:
    normalized = str(value or "").strip().lower()
    if normalized.startswith("sha256:"):
        normalized = normalized.split(":", 1)[1]
    if len(normalized) != 64:
        return None
    if any(character not in "0123456789abcdef" for character in normalized):
        return None
    return normalized


def _expected_size(payload: Mapping[str, Any]) -> Optional[tuple[int, int]]:
    size = payload.get("size_px")
    if not isinstance(size, Mapping):
        return None
    try:
        width = int(size.get("w", size.get("width")))
        height = int(size.get("h", size.get("height")))
    except (TypeError, ValueError):
        return None
    return width, height


def _resolve_template_asset(
    *,
    project_root: Path,
    element_id: str,
    variant_index: int,
    payload: Mapping[str, Any],
    issue_path: str,
    issues: list[GuiProjectIssue],
    project_files=None,
) -> Optional[GuiTemplateAsset]:
    raw_path = payload.get("image_path")
    if raw_path is None:
        return None
    if not isinstance(raw_path, str) or not raw_path.strip():
        _issue(
            issues,
            severity="error",
            code="invalid_template_path",
            path=f"{issue_path}.image_path",
            message="image_path must be a non-empty string",
        )
        return None

    relative = Path(raw_path.strip())
    if relative.is_absolute():
        _issue(
            issues,
            severity="error",
            code="absolute_template_path",
            path=f"{issue_path}.image_path",
            message="absolute template paths are not allowed",
        )
        return None
    try:
        if project_files is None:
            resolved = (project_root / relative).resolve(strict=False)
            resolved.relative_to(project_root)
        else:
            from project_core.paths import validate_artifact_ref
            resolved = Path(project_files.resolve_project_ref(validate_artifact_ref(raw_path.strip())))
            if not resolved.is_absolute():
                raise ValueError("file view must return an absolute path")
    except (OSError, ValueError) as exc:
        _issue(
            issues,
            severity="error",
            code="template_path_escape",
            path=f"{issue_path}.image_path",
            message=f"template path escapes project root: {exc}",
        )
        return None
    if not resolved.is_file():
        _issue(
            issues,
            severity="error",
            code="template_missing",
            path=f"{issue_path}.image_path",
            message=f"template file does not exist: {raw_path}",
        )
        return None

    try:
        from screen_selector.cv.image_artifacts.reader import image_reader, is_image_view
        from screen_selector.cv.image_artifacts.contracts import MIME

        if is_image_view(raw_path):
            pixels = image_reader.read(resolved, verify=True, project_files=project_files,
                                       project_ref=raw_path if project_files is not None else None)
            height, width = pixels.shape[:2]
            detected_mime = MIME
        else:
            with Image.open(resolved) as image:
                image.verify()
            with Image.open(resolved) as image:
                width, height = image.size
                detected_mime = Image.MIME.get(image.format or "", "")
    except Exception as exc:
        _issue(
            issues,
            severity="error",
            code="template_decode_failed",
            path=f"{issue_path}.image_path",
            message=f"cannot decode template image: {exc}",
        )
        return None
    if width <= 0 or height <= 0:
        _issue(
            issues,
            severity="error",
            code="template_empty",
            path=f"{issue_path}.image_path",
            message="template image has no pixels",
        )
        return None

    try:
        digest = hashlib.sha256(resolved.read_bytes()).hexdigest()
    except OSError as exc:
        _issue(
            issues,
            severity="error",
            code="template_read_failed",
            path=f"{issue_path}.image_path",
            message=f"cannot read template bytes: {exc}",
        )
        return None
    expected_digest_value = payload.get("sha256") or payload.get("content_hash")
    if expected_digest_value:
        expected_digest = _normalize_digest(expected_digest_value)
        if expected_digest is None:
            _issue(
                issues,
                severity="error",
                code="template_digest_malformed",
                path=f"{issue_path}.sha256",
                message="template digest must be a SHA-256 hex value",
            )
        elif expected_digest != digest:
            _issue(
                issues,
                severity="error",
                code="template_digest_mismatch",
                path=f"{issue_path}.sha256",
                message=(
                    f"template digest mismatch: expected {expected_digest}, "
                    f"got {digest}"
                ),
            )

    expected_size = _expected_size(payload)
    if expected_size is not None and expected_size != (width, height):
        _issue(
            issues,
            severity="error",
            code="template_dimensions_mismatch",
            path=f"{issue_path}.size_px",
            message=(
                f"template dimensions mismatch: expected {expected_size[0]}x"
                f"{expected_size[1]}, got {width}x{height}"
            ),
        )
    declared_mime = str(payload.get("mime") or payload.get("media_type") or "").strip()
    if declared_mime and (
        not declared_mime.startswith("image/")
        or (detected_mime and declared_mime != detected_mime)
    ):
        _issue(
            issues,
            severity="error",
            code="template_mime_mismatch",
            path=f"{issue_path}.mime",
            message=(
                f"declared MIME {declared_mime!r} does not match "
                f"{detected_mime or 'a decoded image'}"
            ),
        )

    role = str(payload.get("role") or payload.get("output_kind") or "").strip().lower()
    return GuiTemplateAsset(
        element_id=element_id,
        variant_index=variant_index,
        relative_path=raw_path.strip(),
        resolved_path=resolved,
        sha256=digest,
        width=width,
        height=height,
        mime=detected_mime or declared_mime,
        role=role,
        stale=bool(payload.get("stale", False)),
        primary=bool(payload.get("is_primary") or payload.get("automation_template")),
    )


def _select_template_variants(
    assets: list[GuiTemplateAsset],
    issues: list[GuiProjectIssue],
) -> tuple[GuiTemplateAsset, ...]:
    selected: dict[str, int] = {}
    element_ids = tuple(dict.fromkeys(asset.element_id for asset in assets))
    for element_id in element_ids:
        element_assets = [asset for asset in assets if asset.element_id == element_id]
        primary_assets = [
            asset for asset in element_assets if asset.primary and not asset.stale
        ]
        if len(primary_assets) > 1:
            _issue(
                issues,
                severity="error",
                code="multiple_primary_template_variants",
                path=f"$.gui_elements[{element_id!r}].image_series",
                message=(
                    "multiple current template variants are marked primary: "
                    + ", ".join(str(asset.variant_index) for asset in primary_assets)
                ),
            )
        candidates = [asset for asset in element_assets if not asset.stale]
        if not candidates:
            _issue(
                issues,
                severity="error",
                code="no_current_template_variant",
                path=f"$.gui_elements[{element_id!r}].image_series",
                message="all decoded template variants are marked stale",
            )
            continue
        chosen = min(
            candidates,
            key=lambda asset: (
                not asset.primary,
                asset.role not in _TEMPLATE_ROLES,
                asset.variant_index,
            ),
        )
        selected[element_id] = chosen.variant_index
    return tuple(
        replace(
            asset,
            selected=selected.get(asset.element_id) == asset.variant_index,
        )
        for asset in assets
    )


def validate_gui_project_document(
    document: GuiProjectDocument,
    *, project_files=None,
) -> GuiProjectValidationReport:
    from project_core.file_view import require_view_project
    require_view_project(document.path, project_files)
    payload = document.payload
    issues: list[GuiProjectIssue] = []
    profile = _document_profile(payload, issues)
    raw_elements = payload.get("gui_elements")
    if not isinstance(raw_elements, list):
        _issue(
            issues,
            severity="error",
            code="invalid_gui_elements",
            path="$.gui_elements",
            message="gui_elements must be an array",
        )
        raw_elements = []

    ids: set[str] = set()
    display_ids: set[str] = set()
    assets: list[GuiTemplateAsset] = []
    project_root = document.path.parent.resolve(strict=True)
    for index, raw_element in enumerate(raw_elements):
        element_path = f"$.gui_elements[{index}]"
        if not isinstance(raw_element, Mapping):
            _issue(
                issues,
                severity="error",
                code="invalid_gui_element",
                path=element_path,
                message="GUI element must be an object",
            )
            continue
        element_id = str(raw_element.get("id") or "").strip()
        if not element_id:
            _issue(
                issues,
                severity="error",
                code="missing_element_id",
                path=f"{element_path}.id",
                message="GUI element id is required",
            )
            element_id = f"<element-{index}>"
        elif element_id in ids:
            _issue(
                issues,
                severity="error",
                code="duplicate_element_id",
                path=f"{element_path}.id",
                message=f"duplicate GUI element id: {element_id!r}",
            )
        ids.add(element_id)

        display_id = str(raw_element.get("display_id") or "").strip()
        if not display_id:
            _issue(
                issues,
                severity="error",
                code="missing_display_id",
                path=f"{element_path}.display_id",
                message="GUI element display_id is required",
            )
        elif display_id in display_ids:
            _issue(
                issues,
                severity="warning",
                code="duplicate_display_id",
                path=f"{element_path}.display_id",
                message=f"duplicate display_id: {display_id!r}",
            )
        display_ids.add(display_id)

        if not isinstance(raw_element.get("bounding_box"), Mapping):
            _issue(
                issues,
                severity="error",
                code="missing_bounding_box",
                path=f"{element_path}.bounding_box",
                message="GUI element bounding_box is required",
            )

        series = raw_element.get("image_series", [])
        if series is None:
            series = []
        if not isinstance(series, list):
            _issue(
                issues,
                severity="error",
                code="invalid_image_series",
                path=f"{element_path}.image_series",
                message="image_series must be an array",
            )
            continue
        for variant_index, variant in enumerate(series):
            variant_path = f"{element_path}.image_series[{variant_index}]"
            if not isinstance(variant, Mapping):
                _issue(
                    issues,
                    severity="error",
                    code="invalid_template_variant",
                    path=variant_path,
                    message="template variant must be an object",
                )
                continue
            asset = _resolve_template_asset(
                project_root=project_root,
                element_id=element_id,
                variant_index=variant_index,
                payload=variant,
                issue_path=variant_path,
                issues=issues,
                project_files=project_files,
            )
            if asset is not None:
                assets.append(asset)

    return GuiProjectValidationReport(
        project_path=document.path,
        document_profile=profile,
        project_sha256=document.sha256,
        assets=_select_template_variants(assets, issues),
        issues=tuple(issues),
    )


def load_and_validate_gui_project(
    path: Path,
    *, project_files=None,
) -> tuple[GuiProjectDocument, GuiProjectValidationReport]:
    document = read_gui_project_document(path)
    report = validate_gui_project_document(document, project_files=project_files)
    report.require_valid()
    return document, report


__all__ = [
    "GuiProjectDocument",
    "GuiProjectIssue",
    "GuiProjectValidationError",
    "GuiProjectValidationReport",
    "GuiTemplateAsset",
    "load_and_validate_gui_project",
    "read_gui_project_document",
    "script_project_files",
    "validate_gui_project_document",
]
