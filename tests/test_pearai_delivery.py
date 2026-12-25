import json
from pathlib import Path
import shutil
import subprocess

import pytest

from ide_interaction.pearai import pearai_protocol


def test_request_is_complete_before_it_becomes_visible_to_watcher(tmp_path, monkeypatch):
    real_replace = pearai_protocol.os.replace
    published = []

    def checked_replace(temporary, destination):
        assert temporary.suffix == '.tmp'
        assert not list(temporary.parent.glob('*.json'))
        payload = json.loads(temporary.read_text(encoding='utf-8'))
        assert payload['id'] == destination.stem
        assert payload['message'] == 'Полный запрос'
        published.append(destination)
        real_replace(temporary, destination)

    monkeypatch.setattr(pearai_protocol.os, 'replace', checked_replace)
    request = pearai_protocol.write_pearai_chat_request(
        workspace=tmp_path, message='Полный запрос', project_json=None, guide_path=None
    )
    assert request is not None and request.is_file()
    assert published == [request]
    assert list(request.parent.iterdir()) == [request]


def test_failed_request_publication_cleans_partial_file(tmp_path, monkeypatch):
    def fail(*args):
        raise OSError('disk unavailable')

    monkeypatch.setattr(pearai_protocol.os, 'replace', fail)
    request = pearai_protocol.write_pearai_chat_request(
        workspace=tmp_path, message='request', project_json=None, guide_path=None
    )
    assert request is None
    assert list((tmp_path / 'pearai_artifacts/requests').iterdir()) == []


def test_missing_explicit_context_is_reported(tmp_path):
    with pytest.raises(FileNotFoundError):
        pearai_protocol.build_pearai_context_message(project_json=tmp_path / 'missing.json', guide_path=None)


def test_built_pearai_bridge_delivery_contracts(tmp_path):
    node = shutil.which('node')
    if node is None:
        pytest.skip('Node.js is required for the built bridge contract')
    script = Path(__file__).with_name('js') / 'pearai_delivery.cjs'
    result = subprocess.run([node, str(script), str(tmp_path)], capture_output=True,
                            text=True, encoding='utf-8', timeout=20)
    assert result.returncode == 0, result.stdout + result.stderr
