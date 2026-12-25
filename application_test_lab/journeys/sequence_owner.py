"""Real ten-frame owner/tool/Code qualification with local proposals, no model."""

from dataclasses import asdict
import json

from .base import PrerequisiteUnavailable
from .agent_setup import attach_sequence_samples
from .llm_services import worker
from .sequence_agent import _execute_program, _review_program_in_code
from .sequence_agent_fixture import materialize_sequence_fixture, evaluate_sequence_tracking, flatten_observations


def sequence_owner(ex):
    from ai_agent.contracts import ActionRequest, ActionStatus
    from ai_agent.ui.selector_integration import open_selector_agent_workspace
    from screen_selector.cv.result_store.temporal_store import TemporalRunStoreService
    from screen_selector.cv.sequences.adapters.temporal_store_query import SequenceResultQueryAdapter
    from screen_selector.cv.timeline.selection.models import TimelineInterval, TimelineIntervalSelection, TimelineSelectionSnapshot

    manifest, oracle = ex.parameters['input_manifest'], ex.parameters['evaluator_oracle']
    if not manifest or not oracle:
        raise PrerequisiteUnavailable('Supply the separate ten-frame input and evaluator manifests')
    fixture = yield from worker(ex, lambda: materialize_sequence_fixture(manifest, ex.output), operation='fixture.ten_frame_input')
    if len(fixture.frame_paths) != 10 or fixture.manifest['original_indices'] != list(range(170, 180)):
        raise PrerequisiteUnavailable('This visually authored seed requires exactly LASIESTA frames 170–179')
    ex.final_evidence.update(model_requests=0, native_agent_qualified=False, proposal_source='local-test-author',
                             input_sha256=fixture.input_sha256, frame_count=10, oracle_transmitted=False)
    capture = ex.selector.screen_capture_widget
    if capture.get_frame_count() or capture.has_pending_media_import():
        raise PrerequisiteUnavailable('Use an empty disposable Capture timeline')
    previous = capture.get_timeline_selection_snapshot()
    ex.audit.watch('capture_frame_count', capture.get_frame_count)
    ex.audit.watch('capture_selection', lambda: asdict(capture.get_timeline_selection_snapshot()))
    ex.defer(capture.controller.apply_timeline_selection_snapshot, previous)
    ex.defer(capture.controller.clear_frames)
    for key, value in (('ai_agent.enabled', True),
                       ('ai_agent.context.allow_images', True), ('ai_agent.context.default_payload_mode', 'text_with_images'),
                       ('ai_agent.competencies.cv.enabled', True)):
        ex.preserve_setting(key, value)
    if not capture.controller.source_controller.replace_media_sources([str(fixture.frame_paths[0].parent)]):
        raise AssertionError('Capture rejected the verified real image folder')
    yield ex.wait(lambda: capture.get_frame_count() == 10 and not capture.has_pending_media_import(), 'Capture imported ten real frames', 45)
    interval = TimelineIntervalSelection(TimelineInterval(0, 2), selection_id='lab-owner-build')
    capture.controller.apply_timeline_selection_snapshot(TimelineSelectionSnapshot((interval,), interval))
    workspace = ex.selector.sequence_workspace
    ex.selector.capture_tabs.setCurrentWidget(ex.selector.sequence_workspace_tab_page)
    workspace.command_snapshot()
    workspace.select_timeline_range(0, 2, 0)
    video = ex.panel.video_cv_workspace
    window = open_selector_agent_workspace(ex.selector)
    ex.defer(window.close)
    yield ex.wait(lambda: not window.is_chat_busy(), 'Model-free Agent workspace is idle', 15)
    images = yield from attach_sequence_samples(ex, window)
    ex.check('Only the three construction frames are attached', [0, 1, 2], [image.source['frame_index'] for image in images],
             matches=[image.source['frame_index'] for image in images] == [0, 1, 2])
    adapter = window.runtime.action_router.adapters['cv']
    ledger = []
    ex.final_evidence['owner_actions'] = ledger
    ex.final_evidence['approved_samples'] = [image.reference() for image in images]
    ex.defer(lambda: (ex.output / 'owner-actions.json').write_text(
        json.dumps(ledger, ensure_ascii=False, indent=2), encoding='utf-8'))

    def read(name, **payload):
        result = window.runtime.apply_action(ActionRequest('cv.sequence.' + name, payload, context=window.context))
        if result.status is not ActionStatus.APPLIED:
            raise AssertionError((name, result.error_code, result.message))
        return result.output_payload

    def apply(name, **payload):
        payload['expected_revision'] = read('inspect')['revision']
        request = ActionRequest('cv.sequence.' + name, payload, context=window.context)
        result = window.runtime.preview_action(request)
        if result.status is not ActionStatus.PREVIEW:
            raise AssertionError((name, result.error_code, result.message))
        record = window._append_action_result(phase='preview', result=result, source_record={}, request=request)
        applied = window._approve_action_record(record)
        if applied is None or applied.status is not ActionStatus.APPLIED:
            raise AssertionError((name, getattr(applied, 'error_code', None)))
        ledger.append({'kind': request.kind, 'status': applied.status.value, 'receipt': applied.output_payload})
        return applied.output_payload

    ex.check('Local samples retain exact owner identity', 3, len(adapter.sequence._images), matches=len(adapter.sequence._images) == 3)
    apply('select_range', start_frame=0, end_frame=9, anchor_frame=0)
    assets = read('inspect')['source_assets']
    ex.check('Exact ten-frame source is visible without host paths', 1, assets,
             matches=len(assets) == 1 and assets[0]['member_count'] == 10
                     and assets[0]['locally_supported'] and 'path' not in assets[0])
    verification = apply('verify_source', asset_id=assets[0]['asset_id'])
    ex.defer(adapter.sequence.source_verification.cancel_owned, verification['job_id'])
    yield ex.wait(lambda: read('source_verification_status', job_id=verification['job_id']).get('state') != 'running',
                  'Capture verified source content before the original tracker run', 30)
    verified = read('source_verification_status', job_id=verification['job_id'])
    ex.check('Original input has a committed content fingerprint', 'completed', verified,
             matches=verified.get('state') == 'completed')
    apply('select_method', provider_id='screph.opencv.tracker_mil.v1')
    apply('configure', seed_image_id=images[0].image_id, seed_bbox=[133, 177, 219, 111])
    yield ex.wait(lambda: workspace.workbench_action_state().can_run,
                  'Authored tracker is ready for the exact selected range', 15)
    started = apply('run')
    ex.defer(adapter.sequence.cancel_owned_run, started['job_id'])
    yield ex.wait(lambda: read('run_status', job_id=started['job_id']).get('state') != 'running', 'Actual Agent-owned tracker finished', 45)
    status = read('run_status', job_id=started['job_id'])
    ex.check('Tracker published every real frame', 'completed / ten frames', status,
             matches=status.get('state') == 'completed' and status.get('visited_count') == 10)
    read('read_observations', job_id=started['job_id'], start_frame=0, end_frame=9, output_kind='track_observation')
    apply('select_frame', frame_index=9)
    yield ex.wait(lambda: capture.get_project_timeline_state()['current_frame'] == 9, 'Agent tool moved the real Capture playhead', 10)
    preparation = apply('prepare_replay_program', job_id=started['job_id'])
    yield ex.wait(lambda: read('replay_status', job_id=preparation['job_id']).get('state') != 'running', 'Owner published the exact replay program', 45)
    publication = read('replay_status', job_id=preparation['job_id'])
    if publication.get('state') != 'completed':
        raise AssertionError(publication)
    artifact = publication['artifact']
    program = yield from _execute_program(ex, video, artifact, 'ten-frame-program')
    yield from _review_program_in_code(ex, workspace, video, artifact)
    run_id = started['runtime_run_id']
    samples = workspace.read_observation_window(run_id, start_frame=3, end_frame=9, output_kind='track_observation')
    frozen = ex.selector.capture_temporal_source_service.freeze_range(0, 9)
    identities = {index: entry.source_frame_ref.to_dict() for index, entry in enumerate(frozen.entries)}
    query = SequenceResultQueryAdapter(TemporalRunStoreService(program['receipt']['result_store']).query_service(), require_output_schema_presentation=True)
    program_samples = query.query_context_observation_window(workspace.command_snapshot().context, program['receipt']['run_id'], start_frame=3, end_frame=9, output_kind='track_observation')
    owner_score = evaluate_sequence_tracking(fixture, oracle, flatten_observations(samples), identities)
    program_score = evaluate_sequence_tracking(fixture, oracle, flatten_observations(program_samples), identities)
    ex.final_evidence.update(owner_actions=ledger, program_execution=program, evaluation=owner_score, program_evaluation=program_score)
    (ex.output / 'owner-actions.json').write_text(json.dumps(ledger, ensure_ascii=False, indent=2), encoding='utf-8')
    ex.check('Independent real-frame geometry passes in GUI and exported program', True, {'owner': owner_score, 'program': program_score}, matches=owner_score['passed'] and program_score['passed'])
    ex.selector.capture_tabs.setCurrentWidget(ex.selector.sequence_workspace_tab_page)
    ex.screenshot('ten-frame-owner-result')
