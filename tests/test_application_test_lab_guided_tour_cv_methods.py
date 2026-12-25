"""Narrow source checks. They are not a qualification of Qt signals or the managed GUI."""
import importlib.util
import json
from copy import deepcopy
from pathlib import Path
import sys
from types import SimpleNamespace as NS

import numpy as np
import pytest

from application_test_lab.guided_tour.cv_methods import (
    ApplyWatch, CVMethodsChapter, compare_masks, make_image, mask_hash, verify_publication,
)
from application_test_lab.guided_tour.cv_methods_story import document
from application_test_lab.guided_tour.scenario import select, validate


def numerical_owner():
    # Read the real Qt-free leaf without importing the rest of the vision composition.
    path = Path(__file__).resolve().parents[1] / 'vision/cv_algorithms/edges.py'
    spec = importlib.util.spec_from_file_location('_tour_canny_owner', path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize('seed', [0, 17, 73129, 2147483647])
def test_real_numerical_owner(seed):
    owner = numerical_owner()
    image = make_image(seed)
    assert np.array_equal(image, make_image(seed))
    low, _ = owner.run_canny(image, owner.CannyParams(20, 40, 3, 3, False))
    high, _ = owner.run_canny(image, owner.CannyParams(20, 180, 3, 3, False))
    restored, _ = owner.run_canny(image, owner.CannyParams(20, 40, 3, 3, False))
    result = compare_masks(low, high, restored)
    assert result['changed_pixels'] > 0 and result['restored_equal']


def packet():
    image = make_image(0)
    mask = np.zeros(image.shape[:2], np.uint8)
    mask[100, 100] = 255  # Only a contract probe, not a fabricated demonstration result.
    params, token, lineage = {'threshold2': 40}, {'source': 'fixture'}, NS(source='fixture', revision=1)
    expected = dict(params=params, token=token, image=image, lineage=lineage,
                    rect=(0., 0., 640., 360.), owner='panel-1', context='context-1')
    request = NS(mode='Edges', ui_mode='single_method', live_preview=False, force_save=True,
                 automatic_revision=1,
                 image=image.copy(), roi_rect=expected['rect'], context_revision='context-1',
                 owner_id='panel-1', input_token_json=json.dumps(token), params_json=json.dumps(params),
                 execution_recipe_hash='recipe-1', execution_recipe=lambda: NS(lineage=lineage),
                 roi_input_token=lambda: token)
    result = NS(ok=True, request=NS(job_id='job-1'), value=NS(request=request, frame=NS(mask=mask.copy())))
    publication = NS(accepted=True, reason='', execution_recipe_hash='recipe-1')
    receipt = NS(method_id='Edges', ui_mode='single_method', job_id='job-1', owner_id='panel-1',
                 parameter_revision=1,
                 context_key='context-1', input_json=request.input_token_json,
                 params_json=request.params_json, recipe_hash='recipe-1',
                 mask_digest=mask_hash(mask), edge_pixels=1, pixels=mask.size)
    return expected, (request, result, publication, receipt, mask)


def test_matching_publication():
    expected, value = packet()
    assert np.array_equal(verify_publication(expected, value), value[-1])


@pytest.mark.parametrize('fault', ['rejected', 'job', 'input', 'params', 'token', 'recipe', 'pixels', 'worker_request'])
def test_mismatch_is_not_success(fault):
    expected, value = packet()
    request, result, publication, receipt, mask = value
    if fault == 'rejected': publication.accepted = False
    elif fault == 'job': receipt.job_id = 'old-job'
    elif fault == 'input': request.image[0, 0] = 0
    elif fault == 'params': request.params_json = '{"threshold2":180}'
    elif fault == 'token': request.roi_input_token = lambda: {'source': 'other'}
    elif fault == 'recipe': publication.execution_recipe_hash = 'other'
    elif fault == 'pixels': mask[100, 100] = 0
    else: result.value.request = NS()
    with pytest.raises(AssertionError):
        verify_publication(expected, value)


@pytest.mark.parametrize('nested_completion', [False, True])
def test_fast_completion_survives_feedback(nested_completion):
    _, value = packet()
    now = [0.]
    jobs = NS(active_request=value[0])
    watch = ApplyWatch(jobs, now=lambda: now[0])
    if nested_completion:
        watch.completed(value)
        jobs.active_request = None
    watch.clicked()
    if not nested_completion:
        watch.completed(value)
    jobs.active_request = None
    now[0] = .9  # feedback passed; a later read of active_request would have lost the request.
    watch.require()
    assert watch.pending is value[0]


def test_late_publication_fails():
    _, value = packet()
    now = [0.]
    watch = ApplyWatch(NS(active_request=value[0]), now=lambda: now[0])
    watch.clicked()
    now[0] = 31.
    watch.completed(value)
    with pytest.raises(TimeoutError):
        watch.require()


def test_one_story_and_no_acceleration():
    story = document()
    validate(story)
    for preset in ('chapter', 'screenshots', 'website'):
        steps, visible = select(story, preset, 'cv_methods', 'connected')
        assert [step['id'] for step in steps] == [f'GT-{n}' for n in range(201, 208)]
        assert len(visible) == 7
        assert all(step['website_s'] == step['duration_s'] for step in steps)
        assert all(len(step['narration']) <= 230 for step in steps)


@pytest.mark.parametrize('framing_fails', [False, True])
def test_mask_preview_layout_is_temporary_even_when_chapter_cleanup_fails(framing_fails):
    original = {'sections': {'preview': 'open'}, 'heights': {'preview': 280},
                'columns': [2, 1], 'arrangement': 'columns'}
    state = deepcopy(original)
    restore_calls = []
    preview = NS(width=lambda: 800 if state['arrangement'] == 'stacked' else 260,
                 height=lambda: state['heights']['preview'] - 250)

    def restore(value, *, persist=False):
        assert persist is False
        restore_calls.append(deepcopy(value))
        state.clear()
        state.update(deepcopy(value))

    controller = NS(snapshot=lambda: deepcopy(state), restore=restore)
    stage = NS(maximum_content_height=lambda: 840,
               minimum_content_height=lambda: 280,
               preferred_content_height=lambda: state['heights']['preview'])
    panel = NS(context_ports=NS(jobs=NS(is_running=False)),
               layout_controller=controller, preview_stage=stage, preview=preview)

    def wait(predicate, message, seconds=25):
        assert predicate(), message
        return 'layout-ready'

    tour = NS(panel=panel, timing=NS(feedback=.1), _wait=wait,
              _settle=lambda _: 'settled')
    chapter = CVMethodsChapter(tour)
    assert list(chapter.enlarge_mask_preview())[-1] == 'layout-ready'
    assert state['arrangement'] == 'stacked'
    assert preview.width() >= 640 and 360 <= preview.height() <= 390
    assert chapter.preview_layout_original == original

    def close_framing():
        if framing_fails:
            raise RuntimeError('framing cleanup failed')

    chapter.source_framing = NS(close=close_framing)
    if framing_fails:
        with pytest.raises(RuntimeError, match='framing cleanup failed'):
            chapter.close()
    else:
        chapter.close()
    assert state == original
    assert restore_calls[-1] == original


@pytest.mark.parametrize('framing_fails', [False, True])
def test_reveal_expands_compressed_operation_row_and_restores_geometry(qtbot, framing_fails):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QComboBox, QGroupBox, QHBoxLayout, QLabel, QVBoxLayout, QWidget
    from application_test_lab.guided_tour.visibility import input_point

    host = QWidget()
    qtbot.addWidget(host)
    host.resize(1280, 720)
    grid = QWidget(host)
    grid.setGeometry(10, 100, 989, 202)
    group = QGroupBox('Построение схемы', grid)
    group.setGeometry(0, 0, 491, 97)
    group_layout = QVBoxLayout(group)
    mode = QComboBox(group)
    mode.addItems(['Без обработки', 'Одна операция'])
    group_layout.addWidget(mode)
    row = QGroupBox(group)
    row_layout = QHBoxLayout(row)
    row_layout.addWidget(QLabel('Операция', row))
    operation = QComboBox(row)
    operation.addItems(['Canny', 'Другая операция'])
    row_layout.addWidget(operation)
    group_layout.addWidget(row)
    group_layout.addWidget(QLabel('Описание текущей операции', group))
    group_layout.setSizeConstraint(QVBoxLayout.SizeConstraint.SetNoConstraint)
    row_layout.setSizeConstraint(QHBoxLayout.SizeConstraint.SetNoConstraint)
    host.show()
    QApplication.processEvents()
    # Exact live failure class: visible ancestry, but stale group allocation
    # leaves the operation selector at one pixel after the mode changes.
    row.setGeometry(5, 36, 481, 10)
    operation.setGeometry(176, 6, 302, 1)
    original = {row: row.minimumHeight(), group: group.minimumHeight()}
    with pytest.raises(RuntimeError, match='Цель находится вне видимой области'):
        input_point(operation, host)

    def settle(seconds):
        QApplication.processEvents()
        return seconds

    panel = NS(context_ports=NS(jobs=NS(is_running=False)), cv_configuration_grid=grid)
    tour = NS(panel=panel, host=host, overlay=NS(avoid=lambda rectangle: None),
              timing=NS(feedback=.1), _settle=settle)
    chapter = CVMethodsChapter(tour)
    list(chapter.reveal(operation))
    assert operation.height() >= operation.minimumSizeHint().height()
    point = input_point(operation, host)
    QTest.mouseClick(operation, Qt.MouseButton.LeftButton, pos=point)
    QApplication.processEvents()
    assert operation.view().isVisible()
    QTest.keyClick(operation.view(), Qt.Key.Key_Down)
    QTest.keyClick(operation.view(), Qt.Key.Key_Return)
    assert operation.currentText() == 'Другая операция'

    def close_framing():
        if framing_fails:
            raise RuntimeError('framing cleanup failed')

    chapter.source_framing = NS(close=close_framing)
    if framing_fails:
        with pytest.raises(RuntimeError, match='framing cleanup failed'):
            chapter.close()
    else:
        chapter.close()
    assert {widget: widget.minimumHeight() for widget in original} == original
    assert chapter.configuration_minimums == {}
