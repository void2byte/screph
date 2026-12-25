"""Bounded template peaks and conservative image-local uniqueness decisions."""

from collections import defaultdict
from dataclasses import asdict, replace
import hashlib
import math

import cv2
import numpy as np

from .gui_features import (as_uint8_image, prepare_template_match_inputs,
    prepare_template_match_scale, template_response_map, _bbox_iou, _checked_cv)
from .template_target_contracts import (MAX_PIXELS, PRODUCER_VERSION, POLICY_VERSION,
    TemplateSearchPolicy, EffectiveTemplateScale, TemplateScaleCoverage, TemplatePeak, TemplateCandidateSet,
    TemplateTargetGroup, UniqueTemplateDecision, canonical_bytes, content_digest,
    effective_scale_plan)


class TemplateTargetInputError(ValueError):
    def __init__(self, reason_code):
        self.reason_code = reason_code
        super().__init__(reason_code)


class _Cancelled(Exception):
    pass


def _checkpoint(cancelled):
    if cancelled is not None and cancelled():
        raise _Cancelled


def _pixel_digest(image):
    channels = "GRAY" if image.ndim == 2 else "BGRA" if image.shape[2] == 4 else "BGR"
    digest = hashlib.sha256(canonical_bytes({"shape": image.shape,
        "dtype": str(image.dtype), "channels": channels}))
    digest.update(memoryview(image).cast("B"))
    return "sha256:" + digest.hexdigest()


def _information_issue(template, mask):
    active = np.ones(template.shape[:2], dtype=bool) if mask is None else mask != 0
    count = int(np.count_nonzero(active))
    if count < 64:
        return "insufficient_active_template_pixels"
    pixels = template[active].reshape(count, -1).astype(np.float32)
    rms = float(np.sqrt(np.mean(np.var(pixels, axis=0))))
    return "invalid_template" if rms == 0 else "low_information_template" if rms < 1 else ""


def _seal(result):
    """Keep the receipt too; a byte cap can never masquerade as a complete set."""
    while True:
        result = replace(result, candidate_set_digest=content_digest(result.content()))
        if len(canonical_bytes(asdict(result))) <= result.policy.max_evidence_bytes:
            return result
        if not result.candidates:
            raise TemplateTargetInputError("evidence_budget_too_small_for_receipt")
        kept = result.candidates[:len(result.candidates) // 2]
        counts = defaultdict(int)
        for candidate in kept:
            counts[candidate.scale_id] += 1
        coverage = tuple(replace(row, retained_peaks=counts[row.scale.scale_id],
            status="truncated" if counts[row.scale.scale_id] < row.retained_peaks else row.status)
            for row in result.coverage)
        result = replace(result, coverage=coverage, candidates=kept,
            reason_codes=tuple(dict.fromkeys((*result.reason_codes, "evidence_budget_exceeded"))))


def produce_template_candidates(image, template, *, policy=None, cancelled=None):
    """Search frozen copies; budget/cancel/error receipts never claim completeness.

    OpenCV calls are indivisible. Cancellation is checked around each call and
    during Python peak/group loops; it does not interrupt matchTemplate itself.
    """
    policy = TemplateSearchPolicy() if policy is None else policy
    if not isinstance(policy, TemplateSearchPolicy):
        raise TypeError("policy must be TemplateSearchPolicy")
    # Inspect metadata before as_uint8_image can materialize a strided/broadcast
    # view. An input outside the budget must not allocate a contiguous copy.
    for pixels in (image, template):
        if (isinstance(pixels, np.ndarray) and pixels.ndim in (2, 3)
                and pixels.shape[0] * pixels.shape[1] > MAX_PIXELS):
            raise TemplateTargetInputError("image_pixel_budget_exceeded")
    try:
        image = as_uint8_image(image)
        template = as_uint8_image(template)
    except (ValueError, TypeError) as exc:
        raise TemplateTargetInputError("invalid_image_input") from exc
    if min(template.shape[:2]) < 8:
        raise TemplateTargetInputError("template_too_small")
    image, template = image.copy(order="C"), template.copy(order="C")
    scales = effective_scale_plan(image.shape, template.shape, policy)
    coverage = [TemplateScaleCoverage(scale, "pending" if scale.possible_positions else "outside_roi",
        reason="" if scale.possible_positions else "template_outside_roi") for scale in scales]
    mask_policy = "none"
    if template.ndim == 3 and template.shape[2] == 4 and np.any(template[:, :, 3] != 255):
        if policy.use_edges or policy.method == "ccoeff_normed":
            raise TemplateTargetInputError("alpha_policy_unsupported")
        if not np.any(template[:, :, 3]):
            raise TemplateTargetInputError("empty_alpha_mask")
        mask_policy = "alpha_binary_nonzero"
    candidates, issues = [], []
    check = lambda: _checkpoint(cancelled)
    index = None
    try:
        check()
        inputs = prepare_template_match_inputs(image, template, policy.method,
                                              policy.use_edges, checkpoint=check)
        if mask_policy == "none":
            inputs = replace(inputs, alpha_mask=None)
        for index, scale in enumerate(scales):
            check()
            if not scale.possible_positions:
                continue
            scaled, mask = prepare_template_match_scale(inputs, scale.size, checkpoint=check)
            issue = _information_issue(scaled, mask)
            if issue:
                coverage[index] = replace(coverage[index], status="invalid_template", reason=issue)
                issues.append(issue)
                break
            scores = template_response_map(inputs, scaled, mask, checkpoint=check)
            expected_shape = (image.shape[0] - scale.size[1] + 1,
                              image.shape[1] - scale.size[0] + 1)
            if scores.shape != expected_shape:
                coverage[index] = replace(coverage[index], status="invalid_response", reason="response_shape_mismatch")
                issues.append("invalid_response")
                break
            invalid = int(scores.size - np.count_nonzero(np.isfinite(scores)))
            coverage[index] = replace(coverage[index], evaluated_positions=int(scores.size), invalid_scores=invalid)
            if invalid:
                coverage[index] = replace(coverage[index], status="invalid_response", reason="nonfinite_scores")
                issues.append("invalid_response")
                break
            above = scores >= policy.threshold
            above_count = int(np.count_nonzero(above))
            maxima = _checked_cv(cv2.dilate, scores, np.ones((3, 3), np.uint8), checkpoint=check)
            peaks = np.asarray(above & (scores == maxima), dtype=np.uint8)
            count, labels, stats, _centroids = _checked_cv(cv2.connectedComponentsWithStats,
                peaks, connectivity=8, ltype=cv2.CV_32S, checkpoint=check)
            peak_count = int(count - 1)
            retain = min(peak_count, policy.max_peaks - len(candidates))
            coverage[index] = replace(coverage[index], above_threshold_count=above_count, peak_count=peak_count)
            for label in range(1, retain + 1):
                if label % 32 == 1:
                    check()
                x, y, pw, ph, area = map(int, stats[label])
                first_x = x + int(np.flatnonzero(labels[y, x:x + pw] == label)[0])
                w, h = scale.size
                candidates.append(TemplatePeak(f"peak_{len(candidates):04}", scale.scale_id,
                    float(scores[y, first_x]), (first_x, y, first_x + w, y + h),
                    (x, y, x + pw, y + ph), area))
            truncated = retain < peak_count
            coverage[index] = replace(coverage[index], status="truncated" if truncated else "evaluated",
                above_threshold_count=above_count, peak_count=peak_count, retained_peaks=retain,
                reason="peak_budget_exceeded" if truncated else "")
            if truncated:
                issues.append("peak_budget_exceeded")
                break
            check()
        if not any(scale.possible_positions for scale in scales):
            issues.append("template_outside_roi")
    except _Cancelled:
        issues.append("cancelled")
        if index is not None and not coverage[index].complete:
            coverage[index] = replace(coverage[index], status="cancelled", reason="cancelled",
                retained_peaks=sum(row.scale_id == scales[index].scale_id for row in candidates))
    except cv2.error:
        issues.append("response_error")
        if index is not None:
            coverage[index] = replace(coverage[index], status="error", reason="response_error")
    result = _seal(TemplateCandidateSet(policy, tuple(image.shape), tuple(template.shape),
        _pixel_digest(image), _pixel_digest(template), mask_policy, tuple(coverage),
        tuple(candidates), tuple(issues)))
    if cancelled is not None and cancelled() and "cancelled" not in result.reason_codes:
        result = _seal(replace(result, reason_codes=(*result.reason_codes, "cancelled")))
    return result


def _validate_receipt(value):
    if (not isinstance(value.policy, TemplateSearchPolicy)
            or type(value.source_shape) is not tuple or type(value.template_shape) is not tuple
            or type(value.coverage) is not tuple or type(value.candidates) is not tuple
            or type(value.reason_codes) is not tuple
            or any(not isinstance(code, str) or not code for code in value.reason_codes)
            or not isinstance(value.search_id, str) or not value.search_id
            or not isinstance(value.mask_policy, str) or value.mask_policy not in {"none", "alpha_binary_nonzero"}
            or any(not isinstance(row, TemplateScaleCoverage) for row in value.coverage)
            or any(not isinstance(row, TemplatePeak) for row in value.candidates)
            or value.schema_version != "gui-template-candidates.v1" or value.producer_version != PRODUCER_VERSION
            or value.policy.version != POLICY_VERSION):
        return False
    try:
        if value.candidate_set_digest != content_digest(value.content()):
            return False
        for shape, digest in ((value.source_shape, value.source_pixel_digest),
                              (value.template_shape, value.template_pixel_digest)):
            if (len(shape) not in (2, 3) or any(type(n) is not int or n <= 0 for n in shape)
                    or len(shape) == 3 and shape[2] not in (3, 4)
                    or shape[0] * shape[1] > MAX_PIXELS
                    or not digest.startswith("sha256:") or len(digest) != 71):
                return False
            int(digest[7:], 16)
        if min(value.template_shape[:2]) < 8:
            return False
        if value.mask_policy == "alpha_binary_nonzero" and (
                len(value.template_shape) != 3 or value.template_shape[2] != 4
                or value.policy.method == "ccoeff_normed" or value.policy.use_edges):
            return False
        plan = effective_scale_plan(value.source_shape, value.template_shape, value.policy)
        if (any(not isinstance(row.scale, EffectiveTemplateScale) for row in value.coverage)
                or tuple(row.scale for row in value.coverage) != plan or len(value.candidates) > value.policy.max_peaks):
            return False
        counts = defaultdict(int)
        ids = set()
        by_scale = {scale.scale_id: scale for scale in plan}
        height, width = value.source_shape[:2]
        for candidate in value.candidates:
            scale = by_scale[candidate.scale_id]
            x1, y1, x2, y2 = candidate.bbox
            px1, py1, px2, py2 = candidate.plateau_bbox
            if (not isinstance(candidate.candidate_id, str) or not candidate.candidate_id
                    or type(candidate.bbox) is not tuple or type(candidate.plateau_bbox) is not tuple
                    or candidate.candidate_id in ids or type(candidate.score) not in (int, float)
                    or not math.isfinite(candidate.score)
                    or candidate.score < value.policy.threshold
                    or any(type(n) is not int for n in (*candidate.bbox, *candidate.plateau_bbox, candidate.plateau_count))
                    or not (0 <= x1 < x2 <= width and 0 <= y1 < y2 <= height)
                    or (x2 - x1, y2 - y1) != scale.size
                    or not (0 <= px1 <= x1 < px2 <= width - scale.size[0] + 1
                            and 0 <= py1 == y1 < py2 <= height - scale.size[1] + 1)
                    or not 1 <= candidate.plateau_count <= (px2 - px1) * (py2 - py1)):
                return False
            ids.add(candidate.candidate_id)
            counts[candidate.scale_id] += 1
        for row in value.coverage:
            numbers = (row.evaluated_positions, row.invalid_scores, row.above_threshold_count,
                       row.peak_count, row.retained_peaks)
            if (any(type(n) is not int or n < 0 for n in numbers)
                    or row.evaluated_positions > row.scale.possible_positions
                    or row.invalid_scores > row.evaluated_positions
                    or row.above_threshold_count > row.evaluated_positions
                    or not row.retained_peaks <= row.peak_count <= row.above_threshold_count
                    or row.retained_peaks != counts[row.scale.scale_id]
                    or row.status == "evaluated" and bool(row.reason)
                    or row.status not in {"evaluated", "outside_roi", "pending", "truncated",
                                          "invalid_response", "invalid_template", "cancelled", "error"}):
                return False
        return len(canonical_bytes(asdict(value))) <= value.policy.max_evidence_bytes
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
        return False


def decide_unique_template_target(candidate_set, *, cancelled=None):
    """Consume a typed complete receipt; neither NMS nor a score gap is authority."""
    if not isinstance(candidate_set, TemplateCandidateSet):
        raise TypeError("TemplateCandidateSet with coverage receipt is required")
    value = candidate_set
    def decision(status, reasons=(), **kwargs):
        return UniqueTemplateDecision(value.candidate_set_digest, status, tuple(reasons), **kwargs)
    if not _validate_receipt(value):
        return decision("invalid_candidate_set", ("invalid_receipt",))
    if "cancelled" in value.reason_codes:
        return decision("cancelled", value.reason_codes)
    if "invalid_response" in value.reason_codes or "response_error" in value.reason_codes:
        return decision("invalid_response", value.reason_codes)
    if "template_outside_roi" in value.reason_codes:
        return decision("invalid_configuration", value.reason_codes)
    if any(row.status == "invalid_template" for row in value.coverage):
        return decision("invalid_template", value.reason_codes)
    if not value.complete:
        return decision("candidate_set_incomplete", value.reason_codes or ("incomplete_coverage",))
    candidates = value.candidates
    parents, degrees = list(range(len(candidates))), [0] * len(candidates)
    bins = defaultdict(list)
    comparisons = 0
    def root(index):
        while parents[index] != index:
            parents[index] = parents[parents[index]]
            index = parents[index]
        return index
    try:
        _checkpoint(cancelled)
        for i, candidate in enumerate(candidates):
            if i % 32 == 0:
                _checkpoint(cancelled)
            x1, y1, x2, y2 = candidate.bbox
            cx, cy = (x1 + x2) / 2., (y1 + y2) / 2.
            bx, by = math.floor(cx / 2), math.floor(cy / 2)
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    for j, ox, oy in bins[(bx + dx, by + dy)]:
                        comparisons += 1
                        if comparisons > value.policy.max_group_comparisons:
                            return decision("candidate_set_incomplete", ("grouping_budget_exceeded",),
                                            grouping_comparisons=comparisons - 1)
                        if comparisons % 32 == 0:
                            _checkpoint(cancelled)
                        other = candidates[j]
                        if (candidate.scale_id != other.scale_id and (cx - ox) ** 2 + (cy - oy) ** 2 <= 4
                                and _bbox_iou(candidate.bbox, other.bbox) >= .85):
                            parents[root(i)] = root(j)
                            degrees[i] += 1
                            degrees[j] += 1
            bins[(bx, by)].append((i, cx, cy))
        members = defaultdict(list)
        for i in range(len(candidates)):
            members[root(i)].append(i)
        groups, reasons = [], []
        for indexes in sorted(members.values(), key=lambda rows: rows[0]):
            _checkpoint(cancelled)
            uncertain = any(degrees[i] != len(indexes) - 1 for i in indexes)
            broad = any(candidates[i].plateau_bbox[2] - candidates[i].plateau_bbox[0] > 3
                        or candidates[i].plateau_bbox[3] - candidates[i].plateau_bbox[1] > 3 for i in indexes)
            codes = tuple(code for flag, code in ((uncertain, "grouping_uncertain"), (broad, "broad_plateau")) if flag)
            reasons.extend(codes)
            representative = min((candidates[i] for i in indexes),
                key=lambda row: (-row.score, row.bbox[1], row.bbox[0], row.candidate_id))
            groups.append(TemplateTargetGroup(f"group_{len(groups):04}",
                tuple(candidates[i].candidate_id for i in indexes), representative.candidate_id,
                representative.bbox, representative.score, codes))
        _checkpoint(cancelled)
    except _Cancelled:
        return decision("cancelled", ("cancelled",), grouping_comparisons=comparisons)
    scores = sorted((group.score for group in groups), reverse=True)
    status = "ambiguous" if reasons or len(groups) > 1 else "unique" if groups else "no_match"
    if len(groups) > 1:
        reasons.append("multiple_groups")
    result = decision(status, tuple(dict.fromkeys(reasons)), groups=tuple(groups),
        selected_group_id=groups[0].group_id if status == "unique" else None,
        grouping_comparisons=comparisons, score_gap=scores[0] - scores[1] if len(scores) > 1 else None)
    if len(canonical_bytes(asdict(value))) + len(canonical_bytes(asdict(result))) > value.policy.max_evidence_bytes:
        return decision("candidate_set_incomplete", ("evidence_budget_exceeded",), grouping_comparisons=comparisons)
    if cancelled is not None and cancelled():
        return decision("cancelled", ("cancelled",), grouping_comparisons=comparisons)
    return result
