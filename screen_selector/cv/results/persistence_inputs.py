"""Data-only inputs and prepared outputs of CV bundle persistence.

The writer has no access to a panel, a selection manager or a live source.
Runtime frames are transferred from a completed worker; they must not be reused
or mutated while their bundle is being written.
"""

from dataclasses import dataclass
from typing import Any

from PySide6.QtGui import QImage

from screen_selector.cv.methods.core.types import CVFrame
from screen_selector.selector.domain.models import ImageAnnotationEntry


@dataclass(frozen=True, slots=True)
class CVPersistenceRaster:
    roi: Any
    mask: Any
    shape_mask: Any
    input_token: dict[str, Any]
    frame: CVFrame | None


@dataclass(frozen=True, slots=True)
class CVBundlePersistenceInput:
    session_path: str
    element_id: str
    region_hint: str
    series_kind: str
    annotation: str
    metadata: dict[str, Any]
    metrics: dict[str, Any]
    raster: CVPersistenceRaster
    canonical_image: QImage
    canonical_source_refs: tuple[str, ...]
    canonical_source_sha256: str
    primary_output_kind: str
    preview: QImage | None
    contours: Any
    result_payloads: dict[str, Any]
    structured_context: dict[str, Any]
    step_previews: tuple[dict[str, Any], ...]


@dataclass(frozen=True, slots=True)
class PreparedBackgroundCVBundle:
    """Written evidence, not an acknowledgement of a Canvas publication."""

    metadata: dict[str, Any]
    annotation: str
    primary_path: str
    run_id: str
    artifact_ref: str
    execution_recipe_hash: str
    entry: ImageAnnotationEntry
    region_rgba: Any = None


@dataclass(frozen=True, slots=True)
class CVApplyPersistenceAdmission:
    """Detached source and original Selector authority, without a model route."""

    target: Any
    input_snapshot: Any
    canonical_image: QImage
    execution_owner_id: str
    replace_image_path: str = ""
    series_kind: str = "cv_result"
