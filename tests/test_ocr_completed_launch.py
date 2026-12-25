"""Fake exact exits and temporary receipts; never launch or terminate a process."""
import hashlib
import json

import pytest

from vision.ocr_service import _archive_exited_successful_launch
from vision.ocr_service_contracts import OCRServiceError
from screph_process import windows_broker_launch as broker_owner


def fixture(directory):
    nonce='a'*32
    receipt_path=directory/('broker-'+nonce+'.json')
    descriptor_path=directory/('launch-'+nonce+'.json')
    descriptor=dict(launch_nonce=nonce,identity={'game':'exact'},broker_receipt=str(receipt_path))
    raw=json.dumps(descriptor).encode();descriptor_path.write_bytes(raw)
    digest=hashlib.sha256(raw).hexdigest()
    host=dict(pid=1,created_at=100);launcher=dict(pid=2,created_at=200)
    publication=dict(launch_nonce=nonce,descriptor_sha256=digest,identity=descriptor['identity'],
                     epoch='b'*32,host_identity=host,launcher_identity=launcher)
    receipt_path.write_text(json.dumps(dict(schema='screph.windows-broker.v1',status='created',
        wmi_returncode=0,launch_nonce=nonce,descriptor_sha256=digest,launcher=launcher,launcher_pid=2)))
    (directory/'lifecycle.json').write_text(json.dumps(dict(publication,status='listening',cleanup_complete=False)))
    (directory/'connection.json').write_text(json.dumps(publication))
    pending=dict(launch_nonce=nonce,descriptor_sha256=digest,descriptor=str(descriptor_path),
                 broker_receipt=str(receipt_path))
    (directory/'pending-launch.json').write_text(json.dumps(pending))
    return publication,receipt_path


def test_exact_exited_success_archives_same_bytes_preserving_history(tmp_path,monkeypatch):
    publication,_=fixture(tmp_path)
    original={p.name:p.read_bytes() for p in tmp_path.iterdir()}
    monkeypatch.setattr(broker_owner,'observe_exact_process',lambda _:dict(exited=True))
    archive=_archive_exited_successful_launch(tmp_path,publication)
    assert archive.read_bytes()==original['pending-launch.json']
    assert not (tmp_path/'pending-launch.json').exists()
    assert all((tmp_path/name).read_bytes()==raw for name,raw in original.items() if name!='pending-launch.json')
    assert json.loads((tmp_path/'lifecycle.json').read_text())['cleanup_complete'] is False


def test_unknown_or_mismatched_success_is_never_archived(tmp_path,monkeypatch):
    monkeypatch.setattr(broker_owner,'observe_exact_process',lambda _:dict(exited=True))
    for change in ('unknown','nonce','descriptor','launcher','lifecycle'):
        directory=tmp_path/change;directory.mkdir()
        publication,receipt_path=fixture(directory)
        if change=='unknown':
            value=json.loads(receipt_path.read_text());value['status']='unknown';receipt_path.write_text(json.dumps(value))
        elif change=='nonce': publication['launch_nonce']='c'*32
        elif change=='descriptor': (directory/('launch-'+'a'*32+'.json')).write_text('{}')
        elif change=='launcher': publication['launcher_identity']=dict(pid=2,created_at=201)
        else:
            value=json.loads((directory/'lifecycle.json').read_text());value['epoch']='c'*32
            (directory/'lifecycle.json').write_text(json.dumps(value))
        raw=(directory/'pending-launch.json').read_bytes()
        with pytest.raises(OCRServiceError): _archive_exited_successful_launch(directory,publication)
        assert (directory/'pending-launch.json').read_bytes()==raw
        assert not list(directory.glob('completed-launch-*'))


def test_each_exact_process_must_have_exited(tmp_path,monkeypatch):
    publication,_=fixture(tmp_path)
    raw=(tmp_path/'pending-launch.json').read_bytes()
    for live_pid in (1,2):
        monkeypatch.setattr(broker_owner,'observe_exact_process',lambda row:dict(exited=row['pid']!=live_pid))
        with pytest.raises(OCRServiceError,match='exit'): _archive_exited_successful_launch(tmp_path,publication)
        assert (tmp_path/'pending-launch.json').read_bytes()==raw
