import hashlib
from pathlib import Path
from types import SimpleNamespace

import pytest

from vision import model_artifacts
from vision.model_asset_status import yolo_model_status
from vision.yolo import download_worker
from vision.yolo.model_manager import YoloModelManager
from vision.yolo.models_registry import YOLO_MODELS_REGISTRY


def test_catalog_downloads_have_pinned_release_assets():
    manager = YoloModelManager()
    for name in YOLO_MODELS_REGISTRY:
        asset = model_artifacts.get_yolo_release_asset(name)
        assert asset.url.endswith('/' + manager.get_model_filename(name))
        assert len(asset.sha256) == 64


@pytest.mark.parametrize('name', ['../other', r'C:\other', 'C:other', 'folder/file',
                                 r'folder\file', 'CON', 'LPT1.pt', '..', 'bad.'])
def test_model_names_cannot_target_other_paths(tmp_path, name):
    manager = YoloModelManager(str(tmp_path / 'absent'))
    with pytest.raises(ValueError):
        manager.resolve_model_path(name)
    assert not (tmp_path / 'absent').exists()


def test_readiness_does_not_create_storage_or_accept_directory(tmp_path):
    root = tmp_path / 'models'
    manager = YoloModelManager(str(root))
    assert not manager.check_model_exists('custom')
    assert yolo_model_status('custom', models_dir=root).status == 'missing'
    assert not root.exists()
    (root / 'custom.pt').mkdir(parents=True)
    assert manager.get_model_path('custom') is None
    assert not yolo_model_status('custom', models_dir=root).is_ready


def test_custom_segment_import_uses_canonical_name_and_protects_existing_file(tmp_path):
    source = tmp_path / 'input.pt'
    source.write_bytes(b'original checkpoint')
    manager = YoloModelManager(str(tmp_path / 'models'))
    destination = manager.import_custom_model(str(source), 'custom.pt', model_type='segment')
    assert Path(destination).name == 'custom-seg.pt'
    assert manager.get_model_path('custom-seg.pt') == destination
    source.write_bytes(b'different checkpoint')
    with pytest.raises(FileExistsError):
        manager.import_custom_model(str(source), 'custom-seg', model_type='segment')
    assert Path(destination).read_bytes() == b'original checkpoint'


def test_failed_custom_import_removes_only_its_partial_file(tmp_path, monkeypatch):
    source = tmp_path / 'input.pt'
    source.write_bytes(b'checkpoint')
    root = tmp_path / 'models'

    def failed_copy(incoming, outgoing, **kwargs):
        outgoing.write(incoming.read(2))
        raise OSError('disk full')

    monkeypatch.setattr('vision.yolo.model_manager.shutil.copyfileobj', failed_copy)
    with pytest.raises(OSError, match='disk full'):
        YoloModelManager(str(root)).import_custom_model(str(source), 'custom')
    assert list(root.iterdir()) == []
    assert source.read_bytes() == b'checkpoint'


@pytest.mark.parametrize('outcome', ['success', 'bad_hash', 'cancelled', 'http_error'])
def test_download_publishes_only_verified_complete_file(tmp_path, monkeypatch, outcome):
    target = tmp_path / 'custom.pt'
    target.write_bytes(b'existing checkpoint')
    content = b'downloaded checkpoint'
    state = {'cancelled': False, 'closed': False}

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            state['closed'] = True

        def raise_for_status(self):
            if outcome == 'http_error':
                raise model_artifacts.requests.HTTPError('server failure')

        def iter_content(self, **kwargs):
            yield content[:3]
            assert target.read_bytes() == b'existing checkpoint'
            state['cancelled'] = outcome == 'cancelled'
            yield content[3:]

    digest = hashlib.sha256(content if outcome != 'bad_hash' else b'other').hexdigest()
    monkeypatch.setattr(model_artifacts, 'get_yolo_release_asset', lambda _: model_artifacts.YoloReleaseAsset(
        'custom', 'https://example.invalid/custom.pt', digest))
    monkeypatch.setattr(model_artifacts.requests, 'get', lambda *args, **kwargs: Response())

    def download():
        return model_artifacts.download_trusted_yolo_release(
            'custom', target, cancelled=lambda: state['cancelled'])

    if outcome == 'success':
        assert download() == target
        assert target.read_bytes() == content
    else:
        error_type = {'bad_hash': ValueError, 'cancelled': InterruptedError,
                      'http_error': model_artifacts.requests.HTTPError}[outcome]
        with pytest.raises(error_type):
            download()
        assert target.read_bytes() == b'existing checkpoint'
    assert state['closed']
    assert list(tmp_path.iterdir()) == [target]


def test_worker_uses_verified_file_download_and_finishes_after_cancel(tmp_path, monkeypatch):
    worker = download_worker.ModelDownloadWorker([('custom', 'detect', 0)], str(tmp_path))
    events = []
    worker.model_downloaded.connect(lambda *event: events.append(event))
    worker.finished.connect(lambda: events.append('finished'))

    def fake_download(name, path, *, cancelled):
        assert name == 'custom'
        assert path == tmp_path / 'custom.pt'
        assert not cancelled()
        worker.cancel()
        raise InterruptedError('cancelled')

    monkeypatch.setattr(download_worker, 'download_trusted_yolo_release', fake_download)
    worker.run()
    assert events == ['finished']


def test_worker_continues_after_invalid_model_name(tmp_path, monkeypatch):
    worker = download_worker.ModelDownloadWorker(
        [('../bad', 'detect', 0), ('custom', 'detect', 1)], str(tmp_path))
    events = []
    worker.model_downloaded.connect(lambda name, ok, error: events.append((name, ok)))
    worker.finished.connect(lambda: events.append('finished'))
    monkeypatch.setattr(download_worker, 'download_trusted_yolo_release', lambda *args, **kwargs: None)
    monkeypatch.setattr(download_worker, 'yolo_model_status', lambda *args, **kwargs: SimpleNamespace(is_ready=True))
    worker.run()
    assert events == [('../bad', False), ('custom', True), 'finished']
