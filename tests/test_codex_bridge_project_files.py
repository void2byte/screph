from pathlib import Path
import json
import hashlib
import shutil
import subprocess

import pytest

from ide_interaction.agent_handoff_v2.project_file_policy import PROJECT_FILE_CATEGORIES
from ide_interaction.codex_vscode.codex_vscode_launcher import CodexVSCodeInteraction
from tests.test_agent_handoff_originals import _project
from tests.test_trae_and_codex_vscode_interactions import _FakeSettingsManager, _write_live_codex_bridge_window_state


@pytest.mark.parametrize('categories, large_catalog', [( [], False), (['images'], False), (['project_document'], False), (list(PROJECT_FILE_CATEGORIES), False), ([], True)])
def test_compiled_bridge_accepts_selected_project_files_and_rejects_redirection(tmp_path, categories, large_catalog):
    node = shutil.which('node')
    if not node:
        pytest.skip('Node.js is required for the bridge contract')
    canonical, image = _project(tmp_path / 'source')
    payload = json.loads(canonical.read_text(encoding='utf-8'))
    if large_catalog:
        image.write_bytes(b'x' * (16 * 1024 * 1024))
        payload['source_images'][0]['sha256'] = hashlib.sha256(image.read_bytes()).hexdigest()
    for index in range(2, 10 if large_catalog else 3):
        payload['source_images'].append({**payload['source_images'][0], 'id': f'frame-{index}'})
    canonical.write_text(json.dumps(payload), encoding='utf-8')
    workspace = tmp_path / 'code'
    workspace.mkdir()
    guide = tmp_path / 'guide.md'
    guide.write_text('Instructions', encoding='utf-8')
    from ide_interaction.agent_handoff_v2.adapters.delivery_resources import DeliveryResource
    dependency = canonical.parent / 'requirements.txt'
    dependency.write_text('numpy==1.26.3\n', encoding='utf-8')
    runtime_source = DeliveryResource.from_file(source_path=dependency,
        semantic_role='runtime_dependency_source', media_type='text/plain',
        entity_kind='runtime_dependency', entity_id='test-dependency',
        original_name=dependency.name, project_ref=dependency.name)
    settings = _FakeSettingsManager({'codex_vscode.workspace': str(workspace)})
    interaction = CodexVSCodeInteraction(settings_manager=settings)
    interaction.open = lambda workspace=None: True
    interaction._start_codex_bridge_monitor = lambda request_path: None
    _write_live_codex_bridge_window_state(workspace)
    request = interaction.send_generation_request(workspace, canonical, guide,
        project_file_policy={'copy_categories': categories}, delivery_resources=(runtime_source,))
    assert request is not None
    if large_catalog:
        metadata = json.loads(request.read_text(encoding='utf-8'))['agent_handoff_v2']
        transport = json.loads(Path(metadata['bundle_path']).read_text(encoding='utf-8'))
        assert sum(item['size_bytes'] for item in transport['resources']) > 128 * 1024 * 1024
    runner = Path(__file__).with_name('js') / 'codex_bridge_project_files.cjs'
    result = subprocess.run([node, str(runner), str(request)], capture_output=True,
        text=True, encoding='utf-8', timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
