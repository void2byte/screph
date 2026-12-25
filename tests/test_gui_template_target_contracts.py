"""Contract scenarios use prescribed response maps, not image-quality labels."""

from dataclasses import replace

import cv2
import numpy as np
import pytest

from vision.cv_algorithms import gui_features
from vision.cv_algorithms import template_target as target
from vision.cv_algorithms.template_target_contracts import TemplateSearchPolicy, content_digest


def _pixels(size=120, template_size=24):
    random = np.random.default_rng(917)
    return (random.integers(20, 230, (size, size, 3), dtype=np.uint8),
            random.integers(20, 230, (template_size, template_size, 3), dtype=np.uint8))


def _search(monkeypatch, positions, *, scales=(1.,), max_peaks=4096, template_size=24,
            max_group_comparisons=100_000, cancelled=None):
    image, template = _pixels(template_size=template_size)
    calls = []
    def response(inputs, scaled, _mask, *, checkpoint=None):
        score = np.zeros((image.shape[0] - scaled.shape[0] + 1,
                          image.shape[1] - scaled.shape[1] + 1), dtype=np.float32)
        values = positions(len(calls), score) if callable(positions) else positions
        for x, y, confidence in values:
            score[y, x] = confidence
        calls.append(score)
        return score
    monkeypatch.setattr(target, "template_response_map", response)
    policy = TemplateSearchPolicy(scales=scales, max_peaks=max_peaks,
                                  max_group_comparisons=max_group_comparisons)
    candidates = target.produce_template_candidates(image, template, policy=policy, cancelled=cancelled)
    return candidates, target.decide_unique_template_target(candidates), calls, response


@pytest.mark.parametrize("scores", [(.99, .91), (.99, .99)])
def test_two_acceptable_peaks_never_become_unique_by_score_gap(monkeypatch, scores):
    candidates, decision, _, _ = _search(monkeypatch, [(10, 10, scores[0]), (70, 70, scores[1])])
    assert candidates.complete and candidates.counts_exact
    assert decision.decision == "ambiguous" and decision.group_count == 2
    assert decision.selected_group_id is None
    assert decision.score_gap == pytest.approx(scores[0] - scores[1])


def test_overlapping_peaks_of_one_scale_cannot_be_merged(monkeypatch):
    _, decision, _, _ = _search(monkeypatch, [(10, 10, .99), (12, 10, .99)])
    assert decision.decision == "ambiguous" and decision.group_count == 2


def test_independent_targets_on_different_scales_remain_ambiguous(monkeypatch):
    _, decision, _, _ = _search(monkeypatch,
        lambda i, _: [(10 if i == 0 else 60, 10, .99)], scales=(1., 1.5))
    assert decision.decision == "ambiguous" and decision.group_count == 2


def test_rounded_scale_aliases_are_evaluated_once(monkeypatch):
    value, decision, calls, _ = _search(monkeypatch, [(10, 10, .99)], scales=(1., 1.001, 1.002))
    assert len(calls) == len(value.coverage) == 1
    assert value.coverage[0].scale.aliases == (1., 1.001, 1.002)
    assert decision.decision == "unique"


def test_cross_scale_group_requires_all_pairwise_matches(monkeypatch):
    value, decision, _, _ = _search(monkeypatch, [(30, 30, .99)],
        template_size=40, scales=(1., 1.05, 1.1))
    assert value.complete
    assert decision.decision == "ambiguous"
    assert decision.group_count == 1 and "grouping_uncertain" in decision.reason_codes
    assert len(decision.groups[0].member_ids) == 3


def test_pairwise_compatible_cross_scale_peaks_form_one_group(monkeypatch):
    _, decision, _, _ = _search(monkeypatch, [(30, 30, .99)], template_size=40, scales=(1., 1.025))
    assert decision.decision == "unique"
    assert len(decision.groups[0].member_ids) == 2


def test_broad_plateau_is_not_a_unique_localization(monkeypatch):
    def plateau(_index, score):
        score[10:16, 20:26] = .99
        return []
    value, decision, _, _ = _search(monkeypatch, plateau)
    assert value.candidates[0].plateau_bbox == (20, 10, 26, 16)
    assert value.candidates[0].plateau_count == 36
    assert decision.decision == "ambiguous" and "broad_plateau" in decision.reason_codes


def test_old_per_scale_cap_and_display_top_one_are_not_completeness(monkeypatch):
    positions = [(10 + 2 * i, 10, .99 - i * .001) for i in range(10)] + [(70, 70, .91)]
    value, decision, _, response = _search(monkeypatch, positions)
    monkeypatch.setattr(gui_features, "template_response_map", response)
    image, template = _pixels()
    ordinary, _, _ = gui_features.template_match(image, template, threshold=.9, top_k=1)
    assert len(ordinary) == 1 and ordinary[0]["bbox"][0] < 40
    assert len(value.candidates) == decision.group_count == 11
    assert decision.decision == "ambiguous"
    shown = value.candidates[:1]
    assert len(shown) == 1 and decision.group_count == 11
    with pytest.raises(TypeError, match="coverage receipt"):
        target.decide_unique_template_target(shown)


def test_peak_budget_is_an_incomplete_search(monkeypatch):
    value, decision, _, _ = _search(monkeypatch, [(10, 10, .99), (70, 70, .95)], max_peaks=1)
    assert not value.complete and not value.counts_exact
    assert value.coverage[0].peak_count == 2 and value.coverage[0].retained_peaks == 1
    assert decision.decision == "candidate_set_incomplete"


def test_grouping_budget_is_bounded_and_cannot_return_unique(monkeypatch):
    value, decision, _, _ = _search(monkeypatch, [(30, 30, .99)],
        template_size=40, scales=(1., 1.025, 1.05), max_group_comparisons=1)
    assert value.complete
    assert decision.decision == "candidate_set_incomplete"
    assert decision.reason_codes == ("grouping_budget_exceeded",)
    assert decision.grouping_comparisons == 1


def test_missing_or_inconsistent_receipt_is_rejected(monkeypatch):
    value, _, _, _ = _search(monkeypatch, [(10, 10, .99), (70, 70, .95)])
    assert target.decide_unique_template_target(replace(value, candidates=value.candidates[:1])).decision == "invalid_candidate_set"
    incomplete = replace(value, coverage=())
    incomplete = replace(incomplete, candidate_set_digest=content_digest(incomplete.content()))
    assert target.decide_unique_template_target(incomplete).decision == "invalid_candidate_set"


@pytest.mark.parametrize("bad", [np.nan, np.inf, -np.inf])
def test_nonfinite_response_next_to_valid_winner_is_invalid(monkeypatch, bad):
    value, decision, _, _ = _search(monkeypatch, [(10, 10, .99), (70, 70, bad)])
    assert value.coverage[0].invalid_scores == 1
    assert decision.decision == "invalid_response" and not value.complete


def test_raw_scores_are_not_clamped_for_decision(monkeypatch):
    value, decision, _, _ = _search(monkeypatch, [(10, 10, 1.0001)])
    assert value.candidates[0].score > 1
    assert decision.groups[0].score == value.candidates[0].score


@pytest.mark.parametrize("channels", [1, 3, 4])
def test_constant_template_per_channel_is_invalid(channels):
    image, _ = _pixels()
    template = (np.full((24, 24), 30, np.uint8) if channels == 1
                else np.tile(np.array([10, 40, 90, 255][:channels], np.uint8), (24, 24, 1)))
    value = target.produce_template_candidates(image, template, policy=TemplateSearchPolicy(scales=(1.,)))
    assert target.decide_unique_template_target(value).decision == "invalid_template"


@pytest.mark.parametrize("image", [np.empty((0, 0), np.uint8), np.zeros((12, 12), np.float32),
                                  np.zeros((12, 12, 2), np.uint8)])
def test_empty_dtype_and_channel_inputs_fail_before_opencv(image):
    with pytest.raises(target.TemplateTargetInputError, match="invalid_image_input"):
        target.produce_template_candidates(image, image)


@pytest.mark.parametrize("oversized_input", ["source", "template"])
def test_pixel_budget_rejects_views_before_materializing_pixels(monkeypatch, oversized_input):
    image, template = _pixels()
    # The underlying buffer is only three bytes; the logical view exceeds 2MP.
    oversized = np.broadcast_to(np.zeros((1, 1, 3), np.uint8), (1081, 1920, 3))
    if oversized_input == "source":
        image = oversized
    else:
        template = oversized
    def forbidden_copy(*_args, **_kwargs):
        raise AssertionError("oversized view was materialized before admission")
    monkeypatch.setattr(np, "ascontiguousarray", forbidden_copy)
    with pytest.raises(target.TemplateTargetInputError, match="image_pixel_budget_exceeded"):
        target.produce_template_candidates(image, template)


@pytest.mark.parametrize("method", ["ccoeff_normed", "ccorr_normed", "sqdiff_normed"])
@pytest.mark.parametrize("edges", [False, True])
def test_real_response_methods_preserve_two_distinct_targets(method, edges):
    template = np.zeros((28, 28, 3), np.uint8)
    template[5:23, 5:23] = np.random.default_rng(812).integers(30, 230, (18, 18, 3), dtype=np.uint8)
    source = np.zeros((90, 130, 3), np.uint8)
    source[10:38, 12:40] = template
    source[50:78, 90:118] = template
    receipt = target.produce_template_candidates(source, template,
        policy=TemplateSearchPolicy(method=method, use_edges=edges, threshold=.99, scales=(1.,)))
    decision = target.decide_unique_template_target(receipt)
    assert receipt.complete
    assert decision.decision == "ambiguous"
    assert {row.bbox for row in decision.groups} == {(12, 10, 40, 38), (90, 50, 118, 78)}


@pytest.mark.parametrize("method,edges", [("ccoeff_normed", False), ("ccorr_normed", True)])
def test_significant_alpha_is_not_silently_ignored(method, edges):
    image, template = _pixels()
    alpha = np.full(template.shape[:2], 255, np.uint8)
    alpha[:5] = 0
    rgba = np.dstack((template, alpha))
    with pytest.raises(target.TemplateTargetInputError, match="alpha_policy_unsupported"):
        target.produce_template_candidates(image, rgba,
            policy=TemplateSearchPolicy(method=method, use_edges=edges, scales=(1.,)))


@pytest.mark.parametrize("active", [0, 32, 64])
def test_alpha_mask_active_area_and_binary_semantics(active):
    image, template = _pixels()
    alpha = np.zeros(template.shape[:2], np.uint8)
    alpha.flat[:active] = 1  # nonzero means active, not a 1/255 weight
    rgba = np.dstack((template, alpha))
    policy = TemplateSearchPolicy(method="ccorr_normed", scales=(1.,))
    if not active:
        with pytest.raises(target.TemplateTargetInputError, match="empty_alpha_mask"):
            target.produce_template_candidates(image, rgba, policy=policy)
    else:
        value = target.produce_template_candidates(image, rgba, policy=policy)
        assert value.mask_policy == "alpha_binary_nonzero"
        decision = target.decide_unique_template_target(value)
        assert (decision.decision == "invalid_template") == (active < 64)


def test_low_contrast_and_information_lost_on_resize_or_edges():
    image, _ = _pixels()
    checker = (np.indices((24, 24)).sum(axis=0) % 2).astype(np.uint8)
    low = checker + 120
    value = target.produce_template_candidates(image, low, policy=TemplateSearchPolicy(scales=(1.,)))
    assert value.reason_codes == ("low_information_template",)
    for policy in (TemplateSearchPolicy(scales=(.5,)), TemplateSearchPolicy(scales=(1.,), use_edges=True)):
        value = target.produce_template_candidates(image, low, policy=policy)
        assert target.decide_unique_template_target(value).decision == "invalid_template"


def test_outside_scales_are_explicit_and_all_outside_is_not_no_match():
    image, template = _pixels(size=32)
    value = target.produce_template_candidates(image, template, policy=TemplateSearchPolicy(scales=(2., 3.)))
    assert all(row.status == "outside_roi" and row.scale.possible_positions == 0 for row in value.coverage)
    assert target.decide_unique_template_target(value).decision == "invalid_configuration"


def test_cancel_between_scales_and_during_grouping(monkeypatch):
    stopped = [False]
    def one_then_cancel(_i, _score):
        stopped[0] = True
        return [(10, 10, .99)]
    value, decision, calls, _ = _search(monkeypatch, one_then_cancel,
        scales=(1., 1.5), cancelled=lambda: stopped[0])
    assert len(calls) == 1 and decision.decision == "cancelled" and not value.complete
    value, _, _, _ = _search(monkeypatch, [(10, 10, .99)])
    assert target.decide_unique_template_target(value, cancelled=lambda: True).decision == "cancelled"


def test_response_error_and_later_scale_failure_are_not_partial_unique(monkeypatch):
    image, template = _pixels()
    original = target.template_response_map
    calls = []
    def response(*args, **kwargs):
        if calls:
            raise cv2.error("injected response failure")
        calls.append(1)
        return original(*args, **kwargs)
    monkeypatch.setattr(target, "template_response_map", response)
    value = target.produce_template_candidates(image, template, policy=TemplateSearchPolicy(scales=(1., 1.5)))
    assert target.decide_unique_template_target(value).decision == "invalid_response"


def test_evidence_cap_never_publishes_a_truncated_unique(monkeypatch):
    value, _, _, _ = _search(monkeypatch, [(x, y, .99) for x in range(0, 90, 3) for y in range(0, 90, 3)])
    limited = target._seal(replace(value, policy=replace(value.policy, max_evidence_bytes=8000)))
    assert len(limited.candidates) < len(value.candidates)
    assert target.decide_unique_template_target(limited).decision == "candidate_set_incomplete"


@pytest.mark.parametrize("changes", [
    {"mask_policy": "ignored_alpha"}, {"mask_policy": {}}, {"source_shape": [120, 120, 3]},
    {"reason_codes": []}, {"search_id": ""}, {"template_shape": (4, 4, 3)},
])
def test_recomputed_hash_does_not_make_invalid_receipt_valid(monkeypatch, changes):
    value, _, _, _ = _search(monkeypatch, [(10, 10, .99)])
    changed = replace(value, **changes)
    changed = replace(changed, candidate_set_digest=content_digest(changed.content()))
    assert target.decide_unique_template_target(changed).decision == "invalid_candidate_set"


def test_inconsistent_scale_reason_cannot_become_unique(monkeypatch):
    value, _, _, _ = _search(monkeypatch, [(10, 10, .99)])
    changed = replace(value, coverage=(replace(value.coverage[0], reason="incomplete"),))
    changed = replace(changed, candidate_set_digest=content_digest(changed.content()))
    assert target.decide_unique_template_target(changed).decision == "invalid_candidate_set"


def test_cancel_during_final_receipt_creation_is_checked_before_return(monkeypatch):
    stopped = [False]
    original = target._pixel_digest
    def digest(image):
        stopped[0] = True
        return original(image)
    monkeypatch.setattr(target, "_pixel_digest", digest)
    value, decision, _, _ = _search(monkeypatch, [(10, 10, .99)], cancelled=lambda: stopped[0])
    assert not value.complete and decision.decision == "cancelled"


def test_boolean_score_with_recomputed_digest_is_not_a_number_receipt(monkeypatch):
    value, _, _, _ = _search(monkeypatch, [(10, 10, .99)])
    changed = replace(value, candidates=(replace(value.candidates[0], score=True),))
    changed = replace(changed, candidate_set_digest=content_digest(changed.content()))
    assert target.decide_unique_template_target(changed).decision == "invalid_candidate_set"


def test_cancel_during_final_decision_size_check_is_observed(monkeypatch):
    value, _, _, _ = _search(monkeypatch, [(10, 10, .99)])
    stopped = [False]
    original = target.canonical_bytes
    def encode(data):
        if data.get("schema_version") == "gui-unique-template-target.v1":
            stopped[0] = True
        return original(data)
    monkeypatch.setattr(target, "canonical_bytes", encode)
    assert target.decide_unique_template_target(value, cancelled=lambda: stopped[0]).decision == "cancelled"
