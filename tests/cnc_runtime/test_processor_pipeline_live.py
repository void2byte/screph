"""Real persistent Python workers share the same input identity; no LLM calls."""
import hashlib
import json
import sys
import pytest
import numpy as np
from cnc_runtime.processor_pipeline import ProcessorPipeline
from cnc_runtime.vision_processor import inspect_processor
from vision_fixtures import identity


def package(root,roles,shape=(30,40,3)):
    root.mkdir()
    code='''import numpy as np
calls=0
def process(frame,context):
    global calls
    calls+=1
    ports={}
    for role in ROLES:
        mask=np.zeros(frame.shape[:2],np.uint8)
        if role=='stock':mask[5:25,5:35]=255
        if role=='work_area':mask[:]=255
        if role=='exclusion':mask[10:13,10:13]=255
        ports[role]={'kind':'mask','coordinate_space':'source_image_px','units':'px','roi_offset':[0,0],
                     'state':'present' if mask.any() else 'empty','value':mask}
    ports['calls']={'kind':'values','coordinate_space':'none','units':'none','state':'present','value':calls}
    ports['preview']={'kind':'image','coordinate_space':'source_image_px','units':'px','state':'present','value':frame}
    return {'schema_version':'1.0.0','source':{'shape':list(frame.shape),'roi':[0,0,*frame.shape[1::-1]]},'ports':ports}
'''.replace('ROLES',repr(roles)).encode()
    (root/'processor.py').write_bytes(code)
    outputs=[{'key':r,'kind':'mask','coordinate_space':'source_image_px'} for r in roles]+[{'key':'calls','kind':'values','coordinate_space':'none'},
        {'key':'preview','kind':'image','coordinate_space':'source_image_px'}]
    manifest={'schema':'cncvision.processor.v1','entrypoint':{'module':'processor','callable':'process'},'input':{'shape':list(shape)},
              'outputs':outputs,'files':[{'path':'processor.py','size':len(code),'sha256':hashlib.sha256(code).hexdigest()}]}
    (root/'runtime-vision.json').write_text(json.dumps(manifest),encoding='utf-8')
    digest=inspect_processor(root)[1]
    return [{'package':str(root),'digest':digest,'python':sys.executable,'approved':True,'bindings':{role:{'role':role}}} for role in roles]


def test_two_real_workers_multiple_roles_one_execution_per_frame(tmp_path):
    entries=package(tmp_path/'material',['stock','work_area'])+package(tmp_path/'obstacles',['fixture','exclusion'])
    pipeline=ProcessorPipeline(entries)
    processes=[p.process for p in pipeline.processors]
    assert len(processes)==2
    try:
        frame=np.zeros((30,40,3),np.uint8)
        from cnc_runtime.screph_bridge import NoNewFrame
        expired=identity(frame,0);expired['captured_ns']-=1_000_000_000
        with pytest.raises(NoNewFrame,match='Stale input'):pipeline.process_frame(frame,expired)
        assert all(p.poll() is None for p in processes)
        for seq in (1,2):
            key=identity(frame,seq)
            result=pipeline.process_frame(frame,key)
            assert result.document['identity']==key and result.document['ready']
            assert result.document['diagnostics']['p0:calls']['value']==seq
            assert result.document['diagnostics']['p1:calls']['value']==seq
            for prefix in ('p0','p1'):
                assert 'available on request' in result.document['errors'][prefix+':preview']
            assert [row['pid'] for row in result.document['processors']]==[p.pid for p in processes]
            assert sum(o['role']=='exclusion' and o['parent_stock_id'] is not None for o in result.document['objects'])==1
    finally:pipeline.close()
    assert all(p.poll() is not None for p in processes)
