"""Image-local receipts for the GUI template-target numerical kernel.

Pixel digests describe content, never current Canvas/project or click authority.
No Qt, registry, persistent result schema or mutable arrays are owned here.
"""

from dataclasses import asdict, dataclass, field
import hashlib
import json
import math
from uuid import uuid4


PRODUCER_VERSION = "gui-template-peaks.v1"
POLICY_VERSION = "gui-unique-template-policy.v1"
MAX_PIXELS = 2_073_600
MAX_EFFECTIVE_SCALES = 15
MAX_PEAKS = 4096
MAX_GROUP_COMPARISONS = 100_000
MAX_EVIDENCE_BYTES = 4 * 1024 * 1024


def canonical_bytes(value) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=True, allow_nan=False).encode("utf-8")


def content_digest(value) -> str:
    return "sha256:" + hashlib.sha256(canonical_bytes(value)).hexdigest()


@dataclass(frozen=True, slots=True)
class TemplateSearchPolicy:
    method: str = "ccoeff_normed"
    threshold: float = .90
    scales: tuple[float, ...] = (.5, .75, 1., 1.25, 1.5, 1.75, 2.)
    use_edges: bool = False
    max_peaks: int = MAX_PEAKS
    max_group_comparisons: int = MAX_GROUP_COMPARISONS
    max_evidence_bytes: int = MAX_EVIDENCE_BYTES
    version: str = POLICY_VERSION

    def __post_init__(self):
        if self.version != POLICY_VERSION:
            raise ValueError("unsupported_policy_version")
        if self.method not in {"ccoeff_normed", "ccorr_normed", "sqdiff_normed"}:
            raise ValueError("unsupported_matching_method")
        if (isinstance(self.threshold, bool) or not math.isfinite(self.threshold)
                or not 0 <= self.threshold <= 1 or type(self.use_edges) is not bool):
            raise ValueError("invalid_search_parameters")
        scales = tuple(self.scales)
        if (not 1 <= len(scales) <= 64 or any(isinstance(s, bool)
                or not math.isfinite(s) or s <= 0 for s in scales)):
            raise ValueError("invalid_scale_plan")
        object.__setattr__(self, "scales", tuple(float(s) for s in scales))
        for value, maximum in ((self.max_peaks, MAX_PEAKS),
                (self.max_group_comparisons, MAX_GROUP_COMPARISONS),
                (self.max_evidence_bytes, MAX_EVIDENCE_BYTES)):
            if type(value) is not int or not 1 <= value <= maximum:
                raise ValueError("invalid_search_budget")


@dataclass(frozen=True, slots=True)
class EffectiveTemplateScale:
    scale_id: str
    size: tuple[int, int]  # width, height
    aliases: tuple[float, ...]
    possible_positions: int


def effective_scale_plan(source_shape, template_shape, policy):
    height, width = source_shape[:2]
    th, tw = template_shape[:2]
    sizes = {}
    for scale in policy.scales:
        if not math.isfinite(tw * scale) or not math.isfinite(th * scale):
            raise ValueError("invalid_scale_plan")
        size = (max(1, round(tw * scale)), max(1, round(th * scale)))
        sizes.setdefault(size, []).append(scale)
    if len(sizes) > MAX_EFFECTIVE_SCALES:
        raise ValueError("effective_scale_budget_exceeded")
    return tuple(EffectiveTemplateScale(f"scale_{i:02}", (w, h), tuple(aliases),
        (width - w + 1) * (height - h + 1) if w <= width and h <= height else 0)
        for i, ((w, h), aliases) in enumerate(sizes.items()))


@dataclass(frozen=True, slots=True)
class TemplateScaleCoverage:
    scale: EffectiveTemplateScale
    status: str = "pending"
    evaluated_positions: int = 0
    invalid_scores: int = 0
    above_threshold_count: int = 0
    peak_count: int = 0
    retained_peaks: int = 0
    reason: str = ""

    @property
    def complete(self):
        return (
            self.status == "outside_roi" and self.scale.possible_positions == 0
            or self.status == "evaluated" and self.scale.possible_positions > 0
            and self.evaluated_positions == self.scale.possible_positions
            and self.invalid_scores == 0 and self.peak_count == self.retained_peaks
        )


@dataclass(frozen=True, slots=True)
class TemplatePeak:
    candidate_id: str
    scale_id: str
    score: float  # original finite score, not clamped or a probability
    bbox: tuple[int, int, int, int]  # xyxy, half-open, source array physical pixels
    plateau_bbox: tuple[int, int, int, int]  # positions on the response map
    plateau_count: int


@dataclass(frozen=True, slots=True)
class TemplateCandidateSet:
    policy: TemplateSearchPolicy
    source_shape: tuple[int, ...]
    template_shape: tuple[int, ...]
    source_pixel_digest: str
    template_pixel_digest: str
    mask_policy: str
    coverage: tuple[TemplateScaleCoverage, ...]
    candidates: tuple[TemplatePeak, ...]
    reason_codes: tuple[str, ...] = ()
    search_id: str = field(default_factory=lambda: f"search_{uuid4().hex}")
    producer_version: str = PRODUCER_VERSION
    schema_version: str = "gui-template-candidates.v1"
    candidate_set_digest: str = ""

    @property
    def complete(self):
        return (not self.reason_codes and bool(self.coverage)
                and any(row.scale.possible_positions for row in self.coverage)
                and all(row.complete for row in self.coverage))

    @property
    def counts_exact(self):
        return bool(self.coverage) and all(row.status in {"evaluated", "outside_roi"}
                                           for row in self.coverage)

    def content(self):
        value = asdict(self)
        value.pop("search_id")
        value.pop("candidate_set_digest")
        # Fixed preprocessing/grouping values belong to the versioned policy.
        value["numerical_contract"] = {
            "source_conversion": "gray_bgra_to_bgr", "resize": "INTER_AREA",
            "mask_resize": "INTER_NEAREST", "canny": [50, 150],
            "peaks": "3x3_max_8_connected_plateau", "plateau_span_px": 2,
            "group_center_distance_px": 2, "group_minimum_iou": .85,
            "group_membership": "cross_scale_pairwise_clique",
            "coordinates": "source_array_physical_px_xyxy_half_open",
        }
        return value


@dataclass(frozen=True, slots=True)
class TemplateTargetGroup:
    group_id: str
    member_ids: tuple[str, ...]
    representative_id: str
    bbox: tuple[int, int, int, int]
    score: float
    reason_codes: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class UniqueTemplateDecision:
    candidate_set_digest: str
    decision: str
    reason_codes: tuple[str, ...] = ()
    groups: tuple[TemplateTargetGroup, ...] = ()
    selected_group_id: str | None = None
    grouping_comparisons: int = 0
    score_gap: float | None = None  # diagnostic only
    policy_version: str = POLICY_VERSION
    schema_version: str = "gui-unique-template-target.v1"

    @property
    def group_count(self):
        return len(self.groups)
