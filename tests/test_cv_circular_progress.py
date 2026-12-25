"""Circular GUI evidence is editable, mode-scoped and never proves idle."""
import json

import cv2
import numpy as np
import pytest

from vision.cv_algorithms.circular_progress import circular_progress_probe


def _frame(background=40, active=False, color=(210, 210, 210)):
    image = np.full((80, 80, 3), background, np.uint8)
    if active:
        cv2.ellipse(image, (40, 40), (29, 29), 0, 88, 105, color, 2, cv2.LINE_AA)
    return image


@pytest.mark.parametrize('background', [12, 80, 160])
def test_local_stroke_contrast_on_different_backgrounds(background):
    params = dict(center_x=40., center_y=40.)
    positive = circular_progress_probe(_frame(background, True, (245, 245, 245)), params)
    neutral = circular_progress_probe(_frame(background), params)
    assert positive['values']['active_evidence'] is True
    assert positive['mask'].any()
    assert neutral['values']['active_evidence'] is False
    assert neutral['values']['state'] == 'unknown'
    assert neutral['values']['absence_is_idle'] is False
    assert not neutral['mask'].any()


def test_upper_heat_decoration_does_not_count_as_activity():
    image = _frame()
    cv2.ellipse(image, (40, 40), (29, 29), 0, 240, 300, (20, 240, 20), 4)
    assert not circular_progress_probe(image, dict(center_x=40., center_y=40.))['values']['active_evidence']


def test_green_background_requires_a_locally_distinct_stroke():
    params = dict(center_x=40., center_y=40., contrast_threshold=65.)
    neutral = circular_progress_probe(_frame((20, 80, 30)), params)
    assert neutral['values']['green_excess'] == 50.
    assert neutral['values']['green_local_contrast'] == 0.
    assert not neutral['values']['active_evidence']
    assert not neutral['mask'].any()

    positive = circular_progress_probe(_frame((20, 80, 30), True, (40, 150, 50)), params)
    assert positive['values']['pale_contrast'] < params['contrast_threshold']
    assert positive['values']['green_active_evidence']
    assert positive['values']['green_local_contrast'] >= 5.
    ys, xs = np.nonzero(positive['mask'])
    pixels = _frame((20, 80, 30), True, (40, 150, 50))[ys, xs].astype(float)
    assert np.all(pixels[:, 1]-np.maximum(pixels[:, 0], pixels[:, 2]) >= 55.)
    rejected = circular_progress_probe(
        _frame((20, 80, 30), True, (40, 150, 50)),
        {**params, 'green_contrast_threshold': 100.})
    assert not rejected['values']['active_evidence']
    assert not rejected['mask'].any()


@pytest.mark.parametrize('side', [slice(66, 68), slice(71, 74)])
def test_green_stroke_must_exceed_both_radial_sides(side):
    image = _frame()
    image[68:71] = (40, 100, 40)
    image[side] = (40, 110, 40)
    measured = circular_progress_probe(image, dict(center_x=40., center_y=40.))
    assert measured['values']['green_excess'] == 60.
    assert measured['values']['green_local_contrast'] < 0.
    assert not measured['values']['active_evidence']
    assert not measured['mask'].any()


def test_green_thresholds_need_a_majority_of_the_same_rays():
    image = _frame()
    image[40, 66:74, 1] = 70  # Absolute green, but no local contrast.
    image[68:71, 40, 1] = 60  # Both thresholds pass.
    image[40, 10:13, 1] = 50  # Local contrast, but insufficient absolute green.
    image[40, 7:10, 1] = 20
    image[40, 13:15, 1] = 20
    values = circular_progress_probe(image, dict(
        center_x=40., center_y=40., angle_start=0., angle_end=180.))['values']
    assert values['green_excess'] >= 15.
    assert values['green_local_contrast'] >= 5.
    assert not values['green_active_evidence']
    assert not values['active_evidence']


def test_three_pixel_sector_starts_at_six_oclock_toward_seven():
    sampled = circular_progress_probe(_frame(), dict(center_x=40., center_y=40.5))['sample_mask']
    ys, xs = np.nonzero(sampled)
    assert xs.max() == 40 and xs.min() >= 38
    assert ys.min() >= 68 and ys.max() <= 70
    assert xs.max() - xs.min() <= 2 and ys.max() - ys.min() <= 2
    image = _frame()
    cv2.ellipse(image, (40, 40), (29, 29), 0, 60, 80, (245, 245, 245), 2)
    assert not circular_progress_probe(image, dict(center_x=40., center_y=40.))['values']['active_evidence']


@pytest.mark.parametrize('params', [
    {'angle_samples': 1}, {'radial_samples': 3.5}, {'radius': float('nan')},
    {'radius': 1000.}, {'angle_start': 150., 'angle_end': 120.}, {'unexpected': 1},
    {'green_contrast_threshold': 0.}, {'green_contrast_threshold': 511.},
])
def test_invalid_or_clipped_samples_are_not_negative_observations(params):
    with pytest.raises(ValueError):
        circular_progress_probe(_frame(), params)


def test_operation_only_appears_in_gui_automation():
    from screen_selector.cv.app_mode import AppMode
    from screen_selector.cv.methods.composition import build_default_method_registry
    registry = build_default_method_registry()
    for mode in AppMode:
        method = registry.get_method('GUI-Circular-Progress', cv_mode=mode)
        assert (method is not None) is (mode is AppMode.GUI_AUTOMATION)


def test_saved_binding_replays_editable_parameters_through_public_runtime(tmp_path):
    from tests.test_automation_project_cv import _project
    from automation_runtime import evaluate_project_cv
    path = _project(tmp_path)
    document = json.loads(path.read_text(encoding='utf-8'))
    binding = document['gui_elements'][0]['properties']['cv_compute_binding']
    binding.update(mode='GUI-Circular-Progress', cv_mode='gui_automation',
                   params={'center_x': 40., 'center_y': 40., 'contrast_threshold': 35.})
    path.write_text(json.dumps(document), encoding='utf-8')
    pixels = _frame(80, True)
    active = evaluate_project_cv(path, 'area-1', pixels)
    assert active.status == 'ok' and active.values_present
    assert active.values['active_evidence'] is True
    binding['params']['contrast_threshold'] = 250.
    binding['params']['green_threshold'] = 250.
    path.write_text(json.dumps(document), encoding='utf-8')
    revised = evaluate_project_cv(path, 'area-1', pixels)
    assert revised.values['active_evidence'] is False
    assert revised.values['state'] == 'unknown'
    assert revised.binding_sha256 != active.binding_sha256


def test_green_contrast_is_editable_and_published_as_evidence():
    from screen_selector.cv.methods.gui_features.circular_progress import CircularProgressCVMethod
    method = CircularProgressCVMethod()
    params = method.get_default_params(None)
    assert params['green_contrast_threshold'] == 5.
    params.update(center_x=40., center_y=40., contrast_threshold=65.)
    frame = _frame((20, 80, 30), True, (40, 150, 50))
    positive = method.run_as_step(frame, params, {})
    assert positive.metrics['green_active_evidence']
    assert positive.metrics['green_local_contrast'] >= 5.
    params['green_contrast_threshold'] = 100.
    negative = method.run_as_step(frame, params, {})
    assert not negative.metrics['active_evidence']
