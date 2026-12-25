import json
from types import SimpleNamespace

import pytest

from application_test_lab.guided_tour.saved_project import (
    BUNDLED, copy_snapshot, freeze_project, publish_latest, select_snapshot, validate_snapshot,
)


def test_saved_canvas_fixture_is_real_delivery_and_independent_copies(tmp_path):
    original = validate_snapshot(BUNDLED)
    assert original['provenance']['canvas_reopen_verified']
    assert len(original['provenance']['canvas_steps_passed']) == 10
    first, info = copy_snapshot(BUNDLED, tmp_path / 'first')
    second, _ = copy_snapshot(BUNDLED, tmp_path / 'second')
    assert first.read_bytes() == second.read_bytes()
    assert not (first.parent / 'main.py').exists()
    (first.parent / 'main.py').write_text('new_agent_program = True', encoding='utf-8')
    assert not (second.parent / 'main.py').exists()
    assert validate_snapshot(BUNDLED) == original
    assert info['cv_records'] == original['cv_records']


def test_saved_canvas_fixture_timeline_sources_follow_each_copy(tmp_path):
    from screen_selector.capture.domain.project_timeline_state import (
        missing_project_timeline_source_paths, read_project_timeline_state,
    )

    for copy_name in ('first', 'second'):
        descriptor, _ = copy_snapshot(BUNDLED, tmp_path / copy_name)
        timeline_project = descriptor.parent / 'SCREPH_SOURCE_PROJECT' / descriptor.name
        sidecar = timeline_project.with_name(f'{timeline_project.stem}.timeline-state.json')
        raw = json.loads(sidecar.read_text(encoding='utf-8'))
        expected_names = ('original.png', 'shifted.png', 'absent.png')
        expected_relative = [f'../test-images/{name}' for name in expected_names]
        assert [source['path'] for source in raw['sources']] == expected_relative
        assert [clip['source_path'] for clip in raw['clips']] == expected_relative

        state = read_project_timeline_state(timeline_project)
        assert state is not None and state.frame_count == 3
        assert missing_project_timeline_source_paths(state) == ()
        assert [source.path for source in state.sources] == [
            str((descriptor.parent / 'test-images' / name).resolve())
            for name in expected_names
        ]


def test_newly_frozen_canvas_project_keeps_timeline_media_portable(tmp_path):
    from screen_selector.capture.domain.project_timeline_state import (
        missing_project_timeline_source_paths, read_project_timeline_state,
        write_project_timeline_state,
    )

    descriptor, source = copy_snapshot(BUNDLED, tmp_path / 'authored')
    project = descriptor.parent / 'SCREPH_SOURCE_PROJECT' / descriptor.name
    state = read_project_timeline_state(project)
    assert state is not None
    write_project_timeline_state(project, state, resource_root=descriptor.parent)

    manifest = freeze_project(
        descriptor, descriptor.parent / 'test-images', source['cv_records'],
        tmp_path / 'newly-frozen', provenance={'verified': True},
    )
    frozen_descriptor, _ = copy_snapshot(manifest, tmp_path / 'restored')
    frozen_project = frozen_descriptor.parent / 'SCREPH_SOURCE_PROJECT' / frozen_descriptor.name
    restored = read_project_timeline_state(frozen_project)
    assert restored is not None
    assert missing_project_timeline_source_paths(restored) == ()
    assert [source.path for source in restored.sources] == [
        str((frozen_descriptor.parent / 'test-images' / f'{name}.png').resolve())
        for name in ('original', 'shifted', 'absent')
    ]


def test_canvas_export_can_be_selected_from_another_demonstration(tmp_path):
    descriptor, source = copy_snapshot(BUNDLED, tmp_path / 'authored')
    snapshot = freeze_project(descriptor, descriptor.parent / 'test-images', source['cv_records'],
                              tmp_path / 'tour-one/saved-project', provenance={'verified': True})
    publish_latest(tmp_path, snapshot)
    assert select_snapshot(tmp_path) == snapshot.resolve()
    assert select_snapshot(tmp_path, str(BUNDLED)) == BUNDLED.resolve()
    # Subsequent successful Canvas runs can replace the pointer atomically.
    publish_latest(tmp_path, snapshot)
    snapshot.write_text(snapshot.read_text('utf-8') + '\n', encoding='utf-8')
    with pytest.raises(ValueError, match='индекс'):
        select_snapshot(tmp_path)


def test_archived_canvas_bytes_are_checked_before_copy(tmp_path):
    source = json.loads(BUNDLED.read_text('utf-8'))
    copy_snapshot(BUNDLED, tmp_path / 'project')
    manifest = tmp_path / 'manifest.json'
    manifest.write_text(json.dumps(source), encoding='utf-8')
    material = tmp_path / source['descriptor']
    material.write_text('{}', encoding='utf-8')
    with pytest.raises(ValueError, match='изменён'):
        copy_snapshot(manifest, tmp_path / 'working')
    assert not (tmp_path / 'working').exists()
    source['files'] = {'project/../../outside.txt': 'digest'}
    source['descriptor'] = 'project/../../outside.txt'
    manifest.write_text(json.dumps(source), encoding='utf-8')
    with pytest.raises(ValueError, match='вне проекта'):
        validate_snapshot(manifest)


def test_real_saved_demo_project_prepares_a_verified_agent_request(tmp_path, monkeypatch):
    from ide_interaction.codegen.gui.agent_request_builder import AgentRequestBuildInput, CodegenAgentRequestBuilder
    from application_test_lab.guided_tour.project_code_evidence import inspect_delivery, verify_unchanged
    monkeypatch.setenv('SCREPH_CONFIG_DIR', str(tmp_path / 'config'))
    descriptor, source = copy_snapshot(BUNDLED, tmp_path / 'project')
    before = inspect_delivery(descriptor, source['cv_records'])
    values = {'codex_agent.permission_mode': 'confirm'}
    settings = SimpleNamespace(
        get_setting=lambda key, default=None, **_kwargs: values.get(key, default),
        set_setting=lambda key, value: values.__setitem__(key, value),
    )
    request = CodegenAgentRequestBuilder().build(AgentRequestBuildInput(
        user_message='Inspect the saved project', project_json=descriptor, output_dir=descriptor.parent,
        current_code_file=str(descriptor), current_code=descriptor.read_text('utf-8'),
        active_file_path=descriptor, active_snapshot=None, selected_code='',
        guide_paths=(descriptor.parent / 'AGENT_INSTRUCTIONS.md',),
        settings_manager=settings))
    assert request.context_source == 'agent_handoff_v2:screph_code'
    assert request.permission_mode == 'confirm'
    assert request.project_json.read_bytes() == before['canonical'].read_bytes()
    verify_unchanged(descriptor.parent, before['hashes'])
