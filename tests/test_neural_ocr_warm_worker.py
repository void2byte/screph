"""Contained RAM OCR protocol/lifecycle without loading model engines."""
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import threading
import time
from types import SimpleNamespace

import numpy as np
import pytest
from vision import ocr_neural
from vision.ocr_neural_worker import WORKER_SOURCE

BACKEND='rapidocr_ppocrv6_small'
BOUNDARY='''
count=0
def load_engine(request):
    global np
    import numpy as np
    os.write(1,b'native SDK stdout noise')
    os.write(2,b'native SDK stderr noise')
    return object()
def recognize(engine,image):
    global count
    count+=1
    return dict(status='ok',pid=os.getpid(),count=count,pixel_sum=int(image.sum()))
'''
FAKE_WORKER=WORKER_SOURCE.replace('\nengine = None\n',BOUNDARY+'\nengine = None\n')

@pytest.fixture
def selected(tmp_path,monkeypatch):
    ocr_neural.close_neural_ocr_worker()
    specs=[]
    for name in ocr_neural.PROFILES[BACKEND][-2:]:
        path=tmp_path/(name+'.onnx');path.write_bytes(b'pinned fixture')
        specs.append(SimpleNamespace(id='rapidocr.'+name,is_pinned=True,
            sha256=hashlib.sha256(path.read_bytes()).hexdigest(),size_bytes=path.stat().st_size,
            resolve_target=lambda path=path:path))
    monkeypatch.setattr(ocr_neural,'managed_asset_specs_for_component',lambda _:specs)
    monkeypatch.setattr(ocr_neural,'WORKER_SOURCE',FAKE_WORKER)
    yield specs
    ocr_neural.close_neural_ocr_worker()


def recognize(timeout=5,image=None):
    return ocr_neural.recognize_neural(np.zeros((20,40),np.uint8) if image is None else image,
        backend=BACKEND,command=[sys.executable],timeout_sec=timeout)


def test_same_worker_new_pixels_and_ids_no_filesystem_mailbox(selected):
    first=recognize()
    second=recognize(image=np.ones((20,40),np.uint8))
    assert first['pid']==second['pid'] and (first['count'],second['count'])==(1,2)
    assert (first['pixel_sum'],second['pixel_sum'])==(0,800)
    assert first['model_reused'] is False and second['model_reused'] is True
    assert first['transport']==second['transport']=='ram_pipe_v2'
    assert first['request_id']!=second['request_id'] and first['image_sha256']!=second['image_sha256']
    worker=ocr_neural._WORKER
    assert not hasattr(worker,'root') and not hasattr(worker,'process')
    ocr_neural.close_neural_ocr_worker()
    assert worker.exited() and worker.transport.snapshot()['cleanup']['complete'] is True
    assert not worker.transport.snapshot()['thread_alive']


def test_changed_asset_stat_drains_previous_model(selected):
    first=recognize();worker=ocr_neural._WORKER
    path=selected[0].resolve_target();info=path.stat()
    os.utime(path,ns=(info.st_atime_ns,info.st_mtime_ns+1_000_000))
    second=recognize()
    assert first['pid']!=second['pid'] and second['count']==1
    assert worker.exited() and worker.transport.snapshot()['cleanup']['complete']


@pytest.mark.parametrize('fault',['identity','pixel_sha','oversize','duplicate','exit','runtime'])
def test_bad_response_terminal_drains_same_owner(selected,monkeypatch,fault):
    source=FAKE_WORKER
    if fault=='identity':source=source.replace('request_id=header["request_id"],','request_id="stale",')
    elif fault=='pixel_sha':source=source.replace('image_sha256=header["image_sha256"],','image_sha256="f"*64,')
    elif fault=='oversize':source=source.replace('send_report(report)\n    if report',"os.write(protocol_fd,struct.pack('!I',16_000_001))\n    if report")
    elif fault=='duplicate':source=source.replace('send_report(report)\n    if report',"os.write(protocol_fd,struct.pack('!I',13)+b'{\"a\":1,\"a\":2}')\n    if report")
    elif fault=='runtime':source=source.replace("status='ok',pid=","status='runtime_error',pid=")
    else:source='raise SystemExit(3)'
    monkeypatch.setattr(ocr_neural,'WORKER_SOURCE',source)
    with pytest.raises(RuntimeError):recognize()
    assert ocr_neural._WORKER is None


def test_idle_exit_is_reported_without_automatic_retry(selected):
    recognize();worker=ocr_neural._WORKER;worker.close()
    with pytest.raises(RuntimeError,match='exited before'):recognize()
    assert ocr_neural._WORKER is None


def test_busy_admission_does_not_dispatch_second_request(selected):
    recognize()
    with ocr_neural._INFERENCE_SLOT:
        with pytest.raises(RuntimeError,match='already running'):recognize()
    assert recognize()['count']==2


@pytest.mark.parametrize('stage',['request_write','report_read'])
def test_transport_oserror_keeps_primary_stage_and_sanitized_details(selected,monkeypatch,stage):
    recognize();worker=ocr_neural._WORKER
    primary=PermissionError(13,'credential=must-not-leak','private-path');primary.winerror=32
    def fail(*a,**kw):raise primary
    monkeypatch.setattr(worker.transport,'send' if stage=='request_write' else 'drain',fail)
    with pytest.raises(PermissionError) as caught:recognize()
    assert caught.value is primary and primary.ocr_transport_stage==stage
    assert ocr_neural._WORKER is None
    assert ocr_neural.neural_ocr_failure_details(primary)==dict(type='PermissionError',stage=stage,errno=13,winerror=32)
    assert 'private' not in ocr_neural.neural_ocr_failure_message(primary)


@pytest.mark.parametrize('kind',[RuntimeError,ocr_neural.NeuralOCRConfigurationError,KeyboardInterrupt,SystemExit])
def test_cleanup_failure_preserves_primary_and_retains_owner(selected,monkeypatch,kind):
    primary=kind('primary fixture');cleanup=PermissionError(13,'cleanup private','private path')
    def fail(*a,**kw):raise primary
    def close_fail(*a,**kw):raise cleanup
    with monkeypatch.context() as patch:
        patch.setattr(ocr_neural._WarmWorker,'recognize',fail)
        patch.setattr(ocr_neural._WarmWorker,'close',close_fail)
        with pytest.raises(kind) as caught:recognize()
        assert caught.value is primary and primary.ocr_cleanup_error is cleanup
        assert cleanup.ocr_transport_stage=='cleanup' and ocr_neural._WORKER is not None
        assert 'cleanup also failed' in ocr_neural.neural_ocr_failure_message(primary)
        assert 'cleanup private' not in str(primary.__notes__)
    ocr_neural.close_neural_ocr_worker()
    assert ocr_neural._WORKER is None


def test_unconfirmed_transport_cleanup_retains_for_explicit_retry(selected,monkeypatch):
    recognize();worker=ocr_neural._WORKER;worker.close()
    actual=worker.transport.snapshot
    with monkeypatch.context() as patch:
        patch.setattr(worker.transport,'snapshot',lambda:{**actual(),'cleanup':{'complete':False}})
        patch.setattr(worker.transport,'retry_cleanup',lambda **kw:False)
        with pytest.raises(RuntimeError,match='cleanup is incomplete'):ocr_neural.close_neural_ocr_worker()
        assert ocr_neural._WORKER is worker
    ocr_neural.close_neural_ocr_worker()
    assert ocr_neural._WORKER is None


def _config(tmp_path):
    path=tmp_path/'model.onnx';path.write_bytes(b'pinned fixture')
    return dict(version='PP-OCRv6',model_type='small',language='en',assets=[dict(path=str(path),
        sha256=hashlib.sha256(path.read_bytes()).hexdigest(),size_bytes=path.stat().st_size)]*2,
        execution=ocr_neural.DEFAULT_EXECUTION.to_dict())


def _wait_file(path,process):
    deadline=time.monotonic()+10
    while not path.exists() and process.poll() is None and time.monotonic()<deadline:time.sleep(.01)
    assert path.exists(),'Worker did not reach fixture checkpoint'


def _blocked_source(tmp_path):
    boundary=BOUNDARY+'''\ndef recognize(engine,image):
    Path(MARKER).write_text(str(os.getpid()))
    threading.Event().wait(60)
'''.replace('MARKER',repr(str(tmp_path/'blocked')))
    return WORKER_SOURCE.replace('\nengine = None\n',boundary+'\nengine = None\n')


def test_single_reader_observes_eof_during_blocked_native_call(tmp_path):
    source=_blocked_source(tmp_path)
    packet,_=ocr_neural._request_bytes(np.zeros((20,40),np.uint8),_config(tmp_path),'a'*32)
    with subprocess.Popen([sys.executable,'-I','-B','-c',source],stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,stderr=subprocess.PIPE) as process:
        process.stdin.write(packet);process.stdin.flush()
        _wait_file(tmp_path/'blocked',process)
        process.stdin.close()
        assert process.wait(timeout=3)==0
        assert process.stdout.read()==b''


@pytest.mark.skipif(os.name!='nt',reason='Actual Windows atomic containment')
def test_parent_death_reaps_redirector_and_blocked_model(tmp_path):
    import psutil
    source=_blocked_source(tmp_path)
    packet,_=ocr_neural._request_bytes(np.zeros((20,40),np.uint8),_config(tmp_path),'a'*32)
    supervisor='''
import json,os,sys,time
from pathlib import Path
from screph_process.pipe_transport import BoundedProcessTransport
from screph_process.pipe_transport_windows_atomic import WindowsAtomicPipeProcessOwner
root=Path(sys.argv[1])
transport=BoundedProcessTransport([sys.executable,'-I','-B','-c',SOURCE],max_command_bytes=10000,max_stdout_bytes=10000,
    containment='process_tree',cwd=str(root),process_owner_factory=WindowsAtomicPipeProcessOwner)
transport.start();transport.send(PACKET)
limit=time.monotonic()+10
while not (root/'blocked').exists() and time.monotonic()<limit:time.sleep(.01)
(root/'supervisor.json').write_text(json.dumps(dict(parent=os.getpid(),launcher=transport.snapshot()['pid'])))
time.sleep(60)
'''.replace('SOURCE',repr(source)).replace('PACKET',repr(packet))
    owned=[]
    with subprocess.Popen([sys.executable,'-B','-c',supervisor,str(tmp_path)],stdout=subprocess.DEVNULL,stderr=subprocess.PIPE) as process:
        try:
            _wait_file(tmp_path/'supervisor.json',process)
            data=json.loads((tmp_path/'supervisor.json').read_text())
            owned=[psutil.Process(data['parent']),psutil.Process(data['launcher']),
                   psutil.Process(int((tmp_path/'blocked').read_text()))]
            assert owned[1].pid!=owned[2].pid
            owned[0].kill();process.wait(timeout=5)
            limit=time.monotonic()+5
            while any(p.is_running() for p in owned) and time.monotonic()<limit:time.sleep(.01)
            assert all(not p.is_running() for p in owned)
        finally:
            for p in owned:
                if p.is_running():p.kill()


@pytest.mark.parametrize('fault',['header_budget','duplicate','shape','bool_size','pixel_sha','truncated'])
def test_worker_rejects_malformed_framing_before_model_load(tmp_path,fault):
    packet,_=ocr_neural._request_bytes(np.zeros((20,40),np.uint8),_config(tmp_path),'a'*32)
    length=struct.unpack('!I',packet[:4])[0];header=json.loads(packet[4:4+length]);pixels=packet[4+length:]
    if fault=='header_budget':packet=struct.pack('!I',32769)
    elif fault=='duplicate':packet=struct.pack('!I',13)+b'{"a":1,"a":2}'
    elif fault=='truncated':packet=packet[:-1]
    else:
        if fault=='shape':header['shape']=[1,1]
        elif fault=='bool_size':header['pixel_bytes']=True
        else:header['image_sha256']='f'*64
        raw=json.dumps(header).encode();packet=struct.pack('!I',len(raw))+raw+pixels
    with subprocess.Popen([sys.executable,'-I','-B','-c',WORKER_SOURCE],stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,stderr=subprocess.PIPE) as process:
        output,_=process.communicate(packet,timeout=5)
        if fault=='truncated':assert process.returncode==0 and not output
        else:
            assert process.returncode==2
            size=struct.unpack('!I',output[:4])[0]
            report=json.loads(output[4:]);assert len(output)==size+4
            assert report['status']=='runtime_error' and 'worker_failure' in report


def test_unchanged_model_configuration_is_required_in_worker(selected,monkeypatch):
    recognize();worker=ocr_neural._WORKER
    request=_config(selected[0].resolve_target().parent)
    request['language']='other'
    with pytest.raises(ocr_neural.NeuralOCRConfigurationError,match='configuration changed'):
        worker.recognize(np.zeros((20,40),np.uint8),request,time.monotonic()+5)
