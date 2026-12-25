import hashlib
from pathlib import Path
import threading

import pytest

from vision.model_artifacts import HuggingFaceArtifact
from vision.model_paths import contained_model_path
from vision.omniparser import download_worker
from vision.omniparser.model_manager import OmniParserModelManager
from vision.omniparser.models_registry import get_model_info


@pytest.mark.parametrize('relative', ['../outside', '/outside', r'C:\outside', 'C:outside', 'x:stream'])
def test_manifest_paths_stay_relative_to_model_directory(tmp_path, relative):
    with pytest.raises(ValueError):
        contained_model_path(tmp_path, relative)


def test_readiness_does_not_create_omniparser_storage(tmp_path):
    root = tmp_path / 'models'
    manager = OmniParserModelManager(str(root))
    assert not manager.check_model_exists('icon_detect_v2')
    assert not root.exists()


@pytest.mark.parametrize('outcome', ['success', 'network_failure', 'bad_hash', 'cancelled'])
@pytest.mark.parametrize('model_key', ['icon_detect_v2', 'icon_caption_v2'])
def test_model_directory_is_replaced_only_after_complete_download(tmp_path, monkeypatch, outcome, model_key):
    info = get_model_info(model_key)
    root = tmp_path / 'models'
    target = root / info.folder_name
    target.mkdir(parents=True)
    (target / 'existing.pt').write_bytes(b'old model')
    cache = tmp_path / 'cache'
    cache.mkdir()
    expected = {(artifact.repo_id, artifact.remote_path): artifact.remote_path.encode() for artifact in info.artifacts}
    cancel = threading.Event()
    count = 0

    def download(*, repo_id, filename):
        nonlocal count
        count += 1
        assert (target / 'existing.pt').read_bytes() == b'old model'
        assert list(target.iterdir()) == [target / 'existing.pt']
        if outcome == 'network_failure' and count == 2:
            raise OSError('network disconnected')
        if outcome == 'cancelled':
            cancel.set()
        path = cache / Path(filename).name
        path.write_bytes(b'wrong content' if outcome == 'bad_hash' else expected[repo_id, filename])
        return path

    def artifact(repo_id, filename):
        return HuggingFaceArtifact(repo_id, filename, 'fixture-revision',
                                   hashlib.sha256(expected[repo_id, filename]).hexdigest())

    monkeypatch.setattr(download_worker, 'download_huggingface_artifact', download)
    monkeypatch.setattr('vision.model_asset_status.get_huggingface_artifact', artifact)
    worker = download_worker.OmniParserDownloadWorker(model_key, str(root), cancelled=cancel)
    terminal = []
    worker.finished.connect(lambda *args: terminal.append(args))
    success, error = worker.run()
    assert len(terminal) == 1
    assert success == (outcome == 'success')
    if success:
        assert error == ''
        assert set(path.name for path in target.iterdir()) == set(info.required_local_files)
        for item in info.artifacts:
            assert (target / item.local_path).read_bytes() == expected[item.repo_id, item.remote_path]
    else:
        assert error
        assert list(target.iterdir()) == [target / 'existing.pt']
    assert list(root.iterdir()) == [target]


def test_failed_publication_restores_previous_directory(tmp_path, monkeypatch):
    manager = OmniParserModelManager(str(tmp_path))
    target = tmp_path / 'icon_detect'
    target.mkdir()
    (target / 'old.pt').write_bytes(b'old')
    staging = tmp_path / '.download' / 'icon_detect'
    staging.mkdir(parents=True)
    (staging / 'new.pt').write_bytes(b'new')
    from vision.omniparser import model_manager
    real_replace = model_manager.os.replace

    def fail_publication(source, destination):
        if source == staging:
            raise OSError('destination unavailable')
        return real_replace(source, destination)

    monkeypatch.setattr(model_manager.os, 'replace', fail_publication)
    with pytest.raises(OSError, match='destination unavailable'):
        manager.publish_staged_model('icon_detect_v2', staging)
    assert (target / 'old.pt').read_bytes() == b'old'
    assert (staging / 'new.pt').read_bytes() == b'new'
    assert sorted(p.name for p in tmp_path.iterdir()) == ['.download', 'icon_detect']


def test_batch_reports_download_failure_even_when_old_model_exists(qtbot, tmp_path, monkeypatch):
    model = tmp_path / 'icon_detect'
    model.mkdir()
    for filename in get_model_info('icon_detect_v2').required_local_files:
        (model / filename).write_bytes(b'old model')
    monkeypatch.setattr(download_worker.OmniParserDownloadWorker, 'run', lambda self: (False, 'bad hash'))
    batch = download_worker.OmniParserBatchDownloader(['icon_detect_v2'], str(tmp_path))
    events = []
    batch.model_finished.connect(lambda *args: events.append(args))
    batch.all_finished.connect(lambda good, bad: events.append((good, bad, batch._jobs.is_running)))
    batch.start()
    qtbot.waitUntil(lambda: len(events) == 2, timeout=5000)
    assert events == [('icon_detect_v2', False, 'bad hash'), (0, 1, False)]


def test_batch_cancel_reaches_inflight_model(qtbot, tmp_path, monkeypatch):
    started = threading.Event()
    release = threading.Event()

    def download(*, repo_id, filename):
        started.set()
        assert release.wait(5)
        raise OSError('request stopped')

    monkeypatch.setattr(download_worker, 'download_huggingface_artifact', download)
    batch = download_worker.OmniParserBatchDownloader(['icon_detect_v2', 'icon_caption_v2'], str(tmp_path))
    finished = []
    batch.all_finished.connect(lambda *counts: finished.append(counts))
    batch.start()
    try:
        qtbot.waitUntil(started.is_set, timeout=5000)
        batch.cancel()
    finally:
        release.set()
    qtbot.waitUntil(lambda: bool(finished), timeout=5000)
    assert not batch._jobs.is_running
    assert finished == [(0, 1)]
    assert list(tmp_path.iterdir()) == []
