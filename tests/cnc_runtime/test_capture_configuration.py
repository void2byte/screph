"""Actual capture/processor processes retain identity across profile updates."""
import copy
import time
import cv2
from cnc_runtime.batch_capture import Capture
from cnc_runtime.multi import profile,render
from cnc_runtime.vision import Parameters,revision
from test_processor_pipeline_live import package


def test_fragmented_capture_frames_preserve_payload_order_and_limits(qt_application,monkeypatch):
    import base64,pickle
    from types import SimpleNamespace
    from cnc_runtime import batch_capture
    capture=Capture();capture.generation=7
    frames=[];inspections=[];errors=[];halts=[]
    capture.result.connect(frames.append);capture.inspection.connect(inspections.append)
    capture.failed.connect(lambda *args:errors.append(args))
    monkeypatch.setattr(capture,'halt',lambda:halts.append(True))
    def encoded(kind,payload):return base64.b64encode(pickle.dumps((kind,payload)))+b'\n'
    one=(7,b'pixels'*12000,None,'camera',1)
    two=(7,b'later',None,'camera',2)
    three=(7,b'newest',None,'camera',3)
    line=encoded('result',one)
    data=b''
    capture.process=SimpleNamespace(readAllStandardOutput=lambda:data)
    buffer=capture.buffer
    # Neither incomplete protocol data nor an unchanged prefix is a new frame.
    for start in range(0,len(line)-1,997):
        data=line[start:min(start+997,len(line)-1)];capture.read()
        assert not frames and capture.buffer is buffer
    tail=encoded('result',three)
    data=b'\n'+encoded('inspection',{'sequence':2})+encoded('result',two)+tail[:17]
    capture.read()
    assert frames==[two] and inspections==[{'sequence':2}]
    assert bytes(capture.buffer)==tail[:17]
    data=tail[17:];capture.read()
    assert frames==[two,three] and not capture.buffer and not errors
    monkeypatch.setattr(batch_capture,'MAX_LINE_BYTES',32)
    data=b'A'*33;capture.read()
    assert len(errors)==1 and 'unterminated frame exceeds limit' in errors[0][0]
    assert not capture.buffer and halts==[True]


def test_source_failure_requires_restart_and_discards_earlier_queued_frame(qt_application,monkeypatch):
    import base64,pickle
    from types import SimpleNamespace
    capture=Capture();capture.generation=7;capture.active_source=('camera',0,'normal');capture.initial_sent=True
    frames=[];halts=[];writes=[]
    capture.result.connect(frames.append)
    payloads=[('result',(7,None,None,'camera',1)),('error',('Camera lost',7))]
    data=b''.join(base64.b64encode(pickle.dumps(row))+b'\n' for row in payloads)
    capture.process=SimpleNamespace(readAllStandardOutput=lambda:data,write=writes.append)
    monkeypatch.setattr(capture,'isRunning',lambda:True)
    monkeypatch.setattr(capture,'halt',lambda:halts.append(True))
    capture.read()
    assert not capture.source_healthy and not frames
    p=profile();capture.source('camera',0,8,p,Parameters(**p.params))
    assert halts==[True] and capture.pending['generation']==8 and not writes


def test_profile_updates_keep_camera_and_approved_processors(qt_application,tmp_path):
    p=profile();entries=[]
    for role in ('work_area','stock','fixture','exclusion'):
        entries+=package(tmp_path/role,[role],shape=(800,1200,3))
    p.recognition={'mode':'processors','processors':entries}
    params=Parameters(**p.params)
    capture=Capture();frames=[];errors=[];inspections=[]
    capture.inspection.connect(inspections.append)
    capture.result.connect(frames.append)
    capture.failed.connect(lambda reason,generation:errors.append((reason,generation)))
    def wait_for(predicate,seconds=45):
        deadline=time.monotonic()+seconds
        while not predicate() and time.monotonic()<deadline:
            qt_application.processEvents();time.sleep(.01)
        assert predicate(),errors
    def latest(generation):
        return next((row for row in reversed(frames) if row[0]==generation),None)
    try:
        capture.source('batch_demo',None,1,p,params)
        wait_for(lambda:latest(1) is not None)
        first=latest(1);pid=capture.process.processId()
        children=[row['pid'] for row in first[2].vision_map.document['processors']]
        capture.inspect_next();wait_for(lambda:bool(inspections))
        snap=inspections[0]
        assert snap[0]==1 and snap[1].shape==(800,1200,3)
        assert len(snap[3])==4 and all(p['entries'] for p in snap[3])
        assert capture.process.processId()==pid
        for generation in (2,3):
            p=copy.deepcopy(p)
            p.recognition['zones']={'enabled':True,'extract_holes':True,'margin_mm':generation}
            capture.source('batch_demo',None,generation,p,params)
            wait_for(lambda:latest(generation) is not None)
            current=latest(generation)
            assert current[4]>first[4] and current[2].revision==revision(p,params)
            assert capture.process.processId()==pid and capture.run_id==1
            assert [row['pid'] for row in current[2].vision_map.document['processors']]==children
        # Changing the input itself still drains the old source and its children.
        photo=tmp_path/'photo.png';assert cv2.imwrite(str(photo),render()[0])
        capture.source('photo',str(photo),4,p,params)
        wait_for(lambda:latest(4) is not None)
        assert capture.run_id==2 and capture.process.processId()!=pid
        # A still image supplies one observation, so changing its settings must
        # reacquire it instead of configuring an already exhausted source.
        capture.source('photo',str(photo),5,p,params)
        wait_for(lambda:latest(5) is not None)
        assert capture.run_id==3
        assert not errors,errors
    finally:
        capture.stop_event.set();wait_for(lambda:not capture.isRunning(),25)
    assert all(row['status']=='stopped' for row in capture.shutdown_history)
