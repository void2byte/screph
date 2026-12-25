"""Real staged receiver: long preparation never extends camera freshness."""
import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path
import pytest
from cnc_runtime.batch_export import HEADER
from cnc_runtime.target_platform import target

PROGRAM=HEADER+'\nG21 G90 G17 G94\nG54 G91.1\nG0 Z10.000000\nG0 X0.000000 Y0.000000 Z10.000000\nG1 Z-1 F100\nG1 X1 Y0\nG0 Z10\nM5\nM9\nM2\n'


def test_nearly_expired_frame_waits_without_sending_commit(monkeypatch):
    from types import SimpleNamespace
    from cnc_runtime import delivery_worker
    written=[];closed=[]
    staged=dict(revision='a'*64,sha256='b'*64,target=target())
    owner=SimpleNamespace(done=False,sent=False,ready_at=99.,request=staged,
        process=SimpleNamespace(write=written.append,closeWriteChannel=lambda:closed.append(True)))
    monkeypatch.setattr(delivery_worker.time,'monotonic',lambda:100.)
    request=dict(**staged,valid_until_monotonic=100.004)
    assert not delivery_worker.ApplyWorker.dispatch(owner,request)
    assert not owner.sent and not written and not closed
    assert owner.request==staged
    # A later matching observation supplies its real deadline; only one commit.
    request['valid_until_monotonic']=100.3
    assert delivery_worker.ApplyWorker.dispatch(owner,request)
    assert len(written)==1 and closed==[True]
    assert json.loads(written[0])['commit']['valid_until_monotonic']==100.3
    with pytest.raises(ValueError,match='already dispatched'):
        delivery_worker.ApplyWorker.dispatch(owner,request)


@pytest.mark.parametrize('outcome',['accept','stale','different_program','different_target'])
def test_staged_immutable_transaction(tmp_path,outcome):
    request=dict(schema=2,target=target(),revision='a'*64,program=PROGRAM,sha256=hashlib.sha256(PROGRAM.encode()).hexdigest(),
                 mode='folder',axes=[0,0,0],synthetic=True,valid_until_monotonic=0,output_directory=str(tmp_path))
    process=subprocess.Popen([sys.executable,'-B','-m','cnc_runtime.apply_bridge','--ready'],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
    try:
        assert json.loads(process.stdout.readline())=={'boot':1}
        process.stdin.write(json.dumps({'prepare':request}).encode()+b'\n');process.stdin.flush()
        assert json.loads(process.stdout.readline())=={'prepared':1,'revision':request['revision'],'sha256':request['sha256'],'target':request['target']}
        assert not list(tmp_path.iterdir())
        time.sleep(.9)  # Preparation is deliberately older than the frame allowance.
        commit={k:request[k] for k in ('revision','sha256','target')};commit['valid_until_monotonic']=time.monotonic()+(.8 if outcome!='stale' else -.1)
        if outcome=='different_program':commit['sha256']='b'*64
        if outcome=='different_target':commit['target']=target('ncstudio')
        process.stdin.write(json.dumps({'commit':commit}).encode()+b'\n');process.stdin.flush();process.stdin.close()
        receipt=json.loads(process.stdout.readline());process.wait(timeout=8)
        if outcome=='accept':
            assert receipt['status']=='file_prepared',receipt
            assert Path(receipt['file']).read_bytes()==PROGRAM.encode()
            assert not receipt['program_started']
            assert receipt['target']==target()
        else:
            assert receipt['status']=='unknown_or_not_performed'
            assert not list(tmp_path.iterdir())
    finally:
        if process.poll() is None:process.kill();process.wait(timeout=3)
        process.stdout.close();process.stderr.close()
