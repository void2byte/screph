"""Actual exported recipe trace, typed renderers, frozen-frame GUI."""
import importlib.util
import sys
import time
import numpy as np
from PySide6 import QtCore,QtWidgets as W
from cnc_runtime.processing_snapshot import processor_snapshot
from cnc_runtime.screph_bridge import frame_hash


def delivered(tmp_path):
    from screen_selector.cv.code_export import capture_subject,generate_bundle
    from screen_selector.cv.pipeline.models import PipelineSpec,StepSpec,serialize_pipeline_spec
    source={'source_ref':'camera','source_revision':1,'context_revision':1,'shape':[48,64,3],
            'dtype':'uint8','color_order':'BGR','roi':[5,7,50,33]}
    spec=PipelineSpec(spec_id='inspection',steps=[StepSpec('gray','preprocess_grayscale',params={'keep_channels':True}),
        StepSpec('threshold','adaptive_threshold',params={'block_size':9}),StepSpec('contours','extract_contours',params={'area_min':1})])
    subject=capture_subject('inspection',{'run_kind':'linear_pipeline','linear_pipeline_spec':serialize_pipeline_spec(spec)},source_binding=source)
    bundle=generate_bundle(subject);assert bundle.ready,bundle.issues
    for name,data in bundle.files.items():
        path=tmp_path/name;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(data)
    return bundle


def test_trace_of_real_export_is_optional_and_matches_final_outputs(tmp_path):
    from cnc_runtime.vision_processor import Processor,inspect_processor
    bundle=delivered(tmp_path)
    _,digest,_=inspect_processor(tmp_path)
    frame=np.zeros((48,64,3),np.uint8);frame[10:35,14:48]=200
    p=Processor(tmp_path,digest,{},sys.executable,True,required=())
    def identity(seq):return dict(source='camera',session='test',sequence=seq,captured_ns=time.monotonic_ns(),
        clock_domain='host_monotonic_ns',frame_digest=frame_hash(frame),shape=list(frame.shape),profile_digest='test')
    try:
        regular=p.process_frame(frame,identity(1),raw=True)
        traced=p.process_frame(frame,identity(2),raw=True,inspection=True)
        assert 'trace' not in regular
        assert [s['id'] for s in traced['trace']['steps']]==['gray','threshold','contours']
        assert traced['trace']['steps'][1]['parameters']['block_size']==9
        assert all(np.array_equal(a,b) for a,b in zip(regular['ports']['result:contours']['value'],traced['ports']['result:contours']['value']))
        snap=p.last_inspection
        assert any(row.get('png') and row['roi']==[5,7,50,33] for row in snap['entries'])
        assert any(row.get('step',{}).get('method')=='adaptive_threshold' for row in snap['entries'] if row.get('step'))
    finally:p.close()


def test_typed_mixed_outputs_and_nonvisual_values():
    source={'shape':[30,40,3],'roi':[3,4,20,10]}
    def port(kind,value):return dict(kind=kind,value=value,state='present',coordinate_space='base_roi',units='px',roi_offset=[3,4])
    ports={'mask':port('mask',np.full((10,20),255,np.uint8)),
           'points':port('points',[[2,3],[5,6]]),'values':port('values',{'null':None,'false':False,'zero':0}),
           'unknown':port('mesh',[])}
    ports['current_image']={**port('image',np.full((5,7,3),100,np.uint8)),'coordinate_space':'current'}
    ports['duplicate_image']=dict(ports['current_image'])
    snap=processor_snapshot({'name':'mixed'},{'source':source,'ports':ports},{},'digest',{})
    rows={r['key']:r for r in snap['entries']}
    assert rows['mask']['png'] and rows['points']['png']
    assert rows['current_image']['png'] is rows['duplicate_image']['png']
    assert rows['current_image']['roi']==[0,0,7,5] and not rows['current_image']['overlay']
    assert rows['values']['value']=={'null':None,'false':False,'zero':0}
    assert 'png' not in rows['values'] and 'No preview' in rows['unknown']['reason']


def test_inspector_freezes_frame_and_does_not_mutate_proposal(qt_application,tmp_path,monkeypatch):
    from cnc_runtime import workflow
    from cnc_runtime.multi_ui import Window
    monkeypatch.setattr(workflow,'location',lambda:tmp_path/'workflow.json')
    w=Window();panel=w.processing_inspector
    try:
        w.show();panel.show();qt_application.processEvents()
        frame=np.zeros((30,40,3),np.uint8)
        port=dict(kind='mask',state='present',value=np.full((10,20),255,np.uint8),coordinate_space='base_roi',roi_offset=[3,4],units='px')
        snap=processor_snapshot({'name':'test'},{'source':{'shape':list(frame.shape),'roi':[3,4,20,10]},'ports':{'mask':port}},{'mask':{'role':'stock'}},'digest',{})
        epoch=w.batch.epoch
        panel.received((w.generation,frame,{'sequence':7},[snap]))
        item=panel.tree.topLevelItem(1).child(0).child(0);panel.tree.setCurrentItem(item);qt_application.processEvents()
        assert not panel.view.image.isNull() and panel.view.image.width()==40
        assert panel.role.currentData()=='stock'
        panel.overlay.setChecked(False);assert panel.view.image.width()==20
        assert w.batch.epoch==epoch and not w.apply.isEnabled()
        w.frame=np.ones_like(frame);assert panel.snapshot[1] is frame
        w.generation+=1;panel.tick();assert 'изменились' in panel.status.text()
    finally:panel.close();w.close();qt_application.processEvents()
