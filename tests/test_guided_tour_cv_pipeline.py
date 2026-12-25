"""Numeric control and falsification checks; not a qualification of the Windows/Qt UI."""
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace as NS
import ast
import json

import cv2
import numpy as np
import pytest

from application_test_lab.guided_tour.cv_pipeline import (
    CANNY, MEDIAN, CVPipelineChapter, fixture, quality, improvement, verify_steps, verify_graph_layout, verify_apply,
)
from application_test_lab.guided_tour.cv_pipeline_story import document
from application_test_lab.guided_tour.scenario import validate, select


def chain():
    return {'steps': [dict(id='m', type=MEDIAN, enabled=True, params={'kernel': 3}),
                      dict(id='c', type='canny', enabled=True, params=dict(CANNY))]}


def numeric(image, median=False):
    # Exactly the numeric operations from the owners that were read, without imitating a production job.
    work = cv2.medianBlur(image, 3) if median else image
    return cv2.Canny(cv2.cvtColor(work, cv2.COLOR_BGR2GRAY), 50, 150,
                     apertureSize=3, L2gradient=False)


@pytest.mark.parametrize('seed', [0, 17, 73129, 2147483647])
def test_noise_reduction_and_useful_boundary(seed):
    source = fixture(seed)
    original = source.copy()
    before, after = numeric(source), numeric(source, True)
    result = improvement(before, after)
    assert np.array_equal(source, original)
    assert np.array_equal(source, fixture(seed))
    assert np.array_equal(after, numeric(source, True))
    assert result['noise_reduction'] >= .9
    assert result['after']['boundary_coverage'] >= .98


@pytest.mark.parametrize('bad', ['unchanged', 'erased', 'useful_edge_removed'])
def test_fewer_pixels_is_not_enough(bad):
    image = fixture(73129)
    before, good = numeric(image), numeric(image, True)
    after = before.copy() if bad == 'unchanged' else np.zeros_like(good)
    if bad == 'useful_edge_removed':
        after = good.copy()
        after[:200] = 0
    with pytest.raises(AssertionError):
        improvement(before, after)


@pytest.mark.parametrize('bad', ['reverse', 'disabled', 'duplicate_id', 'kernel', 'threshold', 'third_stage'])
def test_wrong_chain_is_not_accepted(bad):
    value = chain()
    steps = value['steps']
    if bad == 'reverse': steps.reverse()
    elif bad == 'disabled': steps[0]['enabled'] = False
    elif bad == 'duplicate_id': steps[0]['id'] = steps[1]['id']
    elif bad == 'kernel': steps[0]['params']['kernel'] = 1
    elif bad == 'threshold': steps[1]['params']['threshold1'] = 90
    else: steps.append(deepcopy(steps[-1]))
    with pytest.raises(AssertionError):
        verify_steps(value)


def _graph():
    return dict(nodes=[dict(id='m', node_type=MEDIAN, position=[0., 0.], params={'kernel': 3}),
                       dict(id='c', node_type='canny', position=[0., 0.], params=dict(CANNY))],
                edges=[dict(source_node_id='m', target_node_id='c', source_port='image', target_port='image')],
                outputs=['c'], revision=dict(semantic=7, layout=2))


def test_layout_verification_allows_only_position_changes_without_mutating_input():
    before = _graph()
    arranged = deepcopy(before)
    arranged['nodes'][1]['position'] = [400., 20.]
    arranged['revision']['layout'] += 1
    verify_graph_layout(before, arranged)
    assert before == _graph()


@pytest.mark.parametrize('bad', ['missing_node', 'identifier', 'parameters', 'edge', 'output',
                                 'semantic_revision', 'extra_layout_revision'])
def test_layout_verification_rejects_processing_changes(bad):
    before, after = _graph(), _graph()
    after['nodes'][0]['position'] = [300., 10.]
    if bad == 'missing_node': after['nodes'].pop()
    elif bad == 'identifier': after['nodes'][0]['id'] = 'other'
    elif bad == 'parameters': after['nodes'][0]['params']['kernel'] = 5
    elif bad == 'edge': after['edges'][0]['source_port'] = 'mask'
    elif bad == 'output': after['outputs'] = ['m']
    elif bad == 'semantic_revision': after['revision']['semantic'] += 1
    else: after['revision']['layout'] += 2
    with pytest.raises(AssertionError):
        verify_graph_layout(before, after)


def packet():
    image = fixture(0)
    mask = numeric(image, True)
    pipeline = chain()
    lineage = NS(source_ref='fixture', source_revision=1, context_revision=1)
    expected = dict(mode='Pipeline', ui_mode='pipeline_linear', owner='owner', context='ctx',
                    rect=(0., 0., 640., 360.), lineage=lineage, image=image, params={},
                    pipeline=pipeline, token={'source': 'fixture'})
    request = NS(mode='Pipeline', ui_mode='pipeline_linear', owner_id='owner', context_revision='ctx',
                 live_preview=False, force_save=True, is_full_image=False, method_flow_json='',
                 roi_rect=expected['rect'], image=image.copy(), params_json='{}',
                 pipeline_json=json.dumps(pipeline), execution_recipe_hash='recipe',
                 execution_recipe=lambda: NS(lineage=lineage), roi_input_token=lambda: {'source': 'fixture'})
    trace = [dict(id=s['id'], type=s['type'], status='ok', stop_pipeline=False, source_identity_stable=True)
             for s in pipeline['steps']]
    frame = NS(mask=mask, metrics={'pipeline_steps': trace}, normalized_status=lambda: 'ok')
    result = NS(ok=True, request=NS(job_id='job'), value=NS(request=request, frame=frame))
    publication = NS(accepted=True, execution_recipe_hash='recipe')
    return expected, request, result, publication, mask.copy()


def test_accepted_publication_contract():
    args = packet()
    assert np.array_equal(verify_apply(*args), args[-1])


@pytest.mark.parametrize('bad', ['publication', 'worker', 'mode', 'source', 'recipe',
                                 'params', 'token', 'stage_id', 'stage_error', 'mask'])
def test_stale_partial_or_unrelated_result_fails(bad):
    expected, request, result, publication, mask = packet()
    if bad == 'publication': publication.accepted = False
    elif bad == 'worker': result.value.request = NS()
    elif bad == 'mode': request.ui_mode = 'pipeline_graph'
    elif bad == 'source': request.image[0, 0] = 0
    elif bad == 'recipe': publication.execution_recipe_hash = 'other'
    elif bad == 'params': request.params_json = '{"changed": true}'
    elif bad == 'token': request.roi_input_token = lambda: {'source': 'other'}
    elif bad == 'stage_id': result.value.frame.metrics['pipeline_steps'][0]['id'] = 'other'
    elif bad == 'stage_error': result.value.frame.metrics['pipeline_steps'][0]['status'] = 'runtime_error'
    else: mask[:] = 0
    with pytest.raises(AssertionError):
        verify_apply(expected, request, result, publication, mask)


def test_deadline_cancels_worker_without_scenario_clock():
    stopped = []
    chapter = NS(watch={'clicked_at': -1000., 'completed_at': None}, error='',
                 jobs=NS(cancel=stopped.append))
    CVPipelineChapter._deadline(chapter)
    assert stopped and chapter.error


def test_story_and_presets():
    story = document()
    validate(story)
    for preset in ('chapter', 'screenshots', 'website'):
        steps, visible = select(story, preset, 'cv_pipeline', 'connected')
        assert [s['id'] for s in steps] == ['GT-501', 'GT-502', 'GT-503', 'GT-504', 'GT-505']
        assert len(visible) == 5
        assert all(
            s['duration_s'] == s['website_s']
            and s['website_narration'] == s['narration']
            and s['narration'].strip()
            for s in steps
        )


def test_no_compute_or_state_injection_in_demonstrated_actions():
    import application_test_lab.guided_tour.cv_pipeline as module
    tree = ast.parse(Path(module.__file__).read_text('utf-8'))
    chapter = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == 'CVPipelineChapter')
    methods = [n for n in chapter.body if isinstance(n, ast.FunctionDef)
               and n.name in {'run', 'apply', 'choose', 'click'}]
    calls = {n.func.attr for method in methods for n in ast.walk(method)
             if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)}
    assert not calls & {'Canny', 'medianBlur', 'run_as_step', 'set_spec', 'hydrate_spec',
                        'set_image_source', 'apply_external_params', 'update_params',
                        'mouseClick', 'sleep', 'qWait', 'setValue', 'setCurrentIndex'}
    assert {'_click_widget', '_choose_widget', '_type_widget', '_point'} <= calls
