import copy
import threading
import pytest
import numpy as np
from cnc_runtime.processor_pipeline import grouped,merge,ProcessorPipeline
from vision_fixtures import identity


def part(ports):
    bundle={'schema_version':'1.0.0','source':{'shape':[30,40,3],'roi':[0,0,40,30]},'ports':ports}
    manifest={'outputs':[{'key':k,'kind':v['kind'],'coordinate_space':v['coordinate_space']} for k,v in ports.items()]}
    return manifest,bundle


def mask(a):return {'kind':'mask','state':'present' if a.any() else 'empty','coordinate_space':'source_image_px','units':'px','roi_offset':[0,0],'value':a}


def fixtures():
    stock=np.zeros((30,40),np.uint8);stock[5:25,5:35]=255
    area=np.full_like(stock,255);empty=np.zeros_like(stock)
    zone=empty.copy();zone[10:13,10:13]=255
    return stock,area,empty,zone


def test_multiple_packages_parent_and_intersection():
    frame=np.zeros((30,40,3),np.uint8);stock,area,empty,zone=fixtures()
    a,b=part({'wood':mask(stock),'table':mask(area)})
    smaller=area.copy();smaller[:2]=0
    c,d=part({'clamps':mask(empty),'mark':mask(zone),'surface':mask(smaller)})
    result=merge([('a',a,b,{'wood':{'role':'stock'},'table':{'role':'work_area'}}),
                  ('b',c,d,{'clamps':{'role':'fixture'},'mark':{'role':'exclusion'},'surface':{'role':'work_area'}})],frame,identity(frame))
    assert result.document['ready'],result.document
    assert not result.layers['work_area'][:2].any()
    exclusion=next(o for o in result.document['objects'] if o['role']=='exclusion')
    assert exclusion['parent_stock_id'] is not None
    assert result.document['publishers']['b:mark']['port']=='mark'
    overlap=copy.deepcopy(b);a2=copy.deepcopy(a)
    wrong=merge([('a',a,b,{'wood':{'role':'stock'},'table':{'role':'work_area'}}),('duplicate',a2,overlap,{'wood':{'role':'stock'}})],frame,identity(frame))
    assert not wrong.document['ready']
    assert any('Overlapping' in s for s in wrong.document['errors'].values())


def test_one_package_for_several_roles_executes_once(monkeypatch):
    frame=np.zeros((30,40,3),np.uint8);stock,area,empty,zone=fixtures()
    manifest,bundle=part({'stock':mask(stock),'work_area':mask(area),'fixture':mask(empty),'exclusion':mask(zone)})
    calls=[];closed=[]
    class Fake:
        def __init__(self,root,digest,bindings,python,approved,**kw):
            self.manifest=manifest;self.digest=digest;self.bindings=bindings;self.pid=123;self.latency=0
        def process_frame(self,f,i,*,raw):
            assert raw and i['frame_digest']==identity(f)['frame_digest'];calls.append(i['sequence']);return bundle
        def close(self):closed.append(True)
    monkeypatch.setattr('cnc_runtime.processor_pipeline.Processor',Fake)
    entries=[{'package':'example','digest':'same','python':'python','approved':True,'bindings':{role:{'role':role}}} for role in ('stock','work_area','fixture','exclusion')]
    assert len(grouped(entries))==1
    pipeline=ProcessorPipeline(entries)
    try:
        result=pipeline.process_frame(frame,identity(frame))
        assert result.document['ready']
        assert calls==[1]
    finally:pipeline.close()
    assert len(closed)==1


@pytest.mark.parametrize('failure',[False,True])
def test_parallel_processors_share_one_frame_and_drain_before_close(monkeypatch,failure):
    frame=np.zeros((30,40,3),np.uint8);key=identity(frame)
    stock,area,empty,zone=fixtures()
    masks=dict(stock=stock,work_area=area,fixture=empty,exclusion=zone)
    barrier=threading.Barrier(4,timeout=5);finished=set();closed=[]
    class Fake:
        def __init__(self,root,digest,bindings,python,approved,**kw):
            self.role=digest;self.bindings=bindings;self.digest=digest;self.pid=len(bindings);self.latency=0
            self.manifest,self.bundle=part({digest:mask(masks[digest])})
        def process_frame(self,f,i,*,raw):
            assert f is frame and i is key and raw
            barrier.wait()  # Serial execution cannot reach this point.
            finished.add(self.role)
            if failure and self.role=='stock':raise ValueError('processor failed')
            return self.bundle
        def close(self):
            assert finished==set(masks)
            closed.append(self.role)
    monkeypatch.setattr('cnc_runtime.processor_pipeline.Processor',Fake)
    entries=[dict(package=role,digest=role,python='python',approved=True,bindings={role:{'role':role}}) for role in masks]
    pipeline=ProcessorPipeline(entries)
    if failure:
        with pytest.raises(ValueError,match='processor failed'):pipeline.process_frame(frame,key)
        with pytest.raises(ValueError,match='processor failed'):pipeline.process_frame(frame,key)
    else:
        result=pipeline.process_frame(frame,key)
        assert result.document['ready'] and result.document['identity']==key
        assert list(result.document['publishers'])==[f'p{i}:{role}' for i,role in enumerate(masks)]
        pipeline.close()
    assert sorted(closed)==sorted(masks)
def test_capture_preserves_startup_failure_without_retry(qt_application,monkeypatch):
    from cnc_runtime.capture_worker import Worker
    from cnc_runtime.multi import profile
    from cnc_runtime import multi,processor_pipeline
    import numpy as np
    calls=[];errors=[];sleeps=[]
    def fail(entries):
        calls.append(entries)
        raise TimeoutError('original import timeout')
    monkeypatch.setattr(processor_pipeline,'ProcessorPipeline',fail)
    monkeypatch.setattr(multi,'render',lambda *_:(np.zeros((8,8,3),np.uint8),{}))
    p=profile();p.recognition={'mode':'processors','processors':[{}]}
    from cnc_runtime.vision import Parameters
    worker=Worker();worker.failed.connect(lambda reason,generation:errors.append((reason,generation)))
    def advance(_):
        sleeps.append(True)
        if len(sleeps)>=3:worker.stop_event.set()
    monkeypatch.setattr(worker,'msleep',advance)
    worker.source('batch_demo',None,7,p,Parameters(**p.params));worker.run()
    assert len(calls)==1 and errors==[('original import timeout',7)]
