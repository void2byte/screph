import json
from pathlib import Path
import subprocess
import sys

import pytest

from application_test_lab import runtime_commands as commands
from application_test_lab.distribution import missing_demo_assets


def test_source_and_installed_launches_use_distinct_entry_points(tmp_path, monkeypatch):
    arguments = ['--application-test-session', 'isolated', '--application-test-workspace', str(tmp_path / 'work space')]
    monkeypatch.setattr(commands, 'packaged', lambda: True)
    assert commands.application_command(tmp_path, Path('python.exe'), arguments) == [sys.executable, *arguments]
    for name in commands.HELPERS:
        command = commands.helper_command(name, ['a b', '--receipt'])
        assert command == [sys.executable, '--application-demo-helper', name, '--application-demo-arguments', 'a b', '--receipt']
    monkeypatch.setattr(commands, 'packaged', lambda: False)
    (tmp_path / 'main.py').write_text('')
    assert commands.application_command(tmp_path, Path(sys.executable), arguments)[1] == str(tmp_path / 'main.py')
    assert commands.helper_command('encode', ['a b']) == [sys.executable, '-m', 'application_test_lab.runtime_commands', 'encode', 'a b']
    with pytest.raises(ValueError):
        commands.helper_command('arbitrary-module', [])


def test_main_routes_packaged_style_helper_arguments_without_starting_application():
    root = Path(__file__).resolve().parents[1]
    result = subprocess.run([sys.executable, str(root / 'main.py'), '--application-demo-helper',
        'capture-target', '--application-demo-arguments', '--help'], cwd=root,
        capture_output=True, timeout=45)
    assert result.returncode == 0, result.stderr.decode(errors='replace')
    assert b'--receipt' in result.stdout and b'--stop-file' in result.stdout


def test_skipped_or_partial_optional_component_is_not_ready(tmp_path):
    assert missing_demo_assets(tmp_path)
    root = tmp_path / 'application_test_lab'
    root.mkdir()
    (root / 'distribution.json').write_text(json.dumps(dict(
        format='screph.demonstrations.distribution.v1', directories=['application_test_lab/fixtures'], files=[])))
    for relative, data in (
        ('narration/ru-RU', {'clips': {'one': {'file': 'voice.mp3'}}}),
        ('canvas_project', {'files': {}}),
        ('agent_annotation', {'images': []}),
    ):
        folder = root / 'fixtures' / relative
        folder.mkdir(parents=True)
        (folder / 'manifest.json').write_text(json.dumps(data))
    audio = root / 'fixtures/narration/ru-RU/voice.mp3'
    assert missing_demo_assets(tmp_path) == ()
    audio.write_bytes(b'audio')
    assert missing_demo_assets(tmp_path) == ()


def test_missing_component_prevents_process_launch(tmp_path, monkeypatch):
    from application_test_lab.controller import LaunchSettings, TestLabController
    from application_test_lab.demonstrations import demo_plan
    monkeypatch.setattr('application_test_lab.distribution.missing_demo_assets', lambda: ('missing',))
    controller = TestLabController(LaunchSettings(tmp_path, tmp_path / 'config', tmp_path / 'workspace'), session_root=tmp_path)
    with pytest.raises(RuntimeError, match='не установлены'):
        controller.run(demo_plan(['demo.canvas-project'], {}))
    assert not controller.session.is_process_running
    assert not controller.is_running
