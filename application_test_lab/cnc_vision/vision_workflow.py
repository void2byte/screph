"""CV-first live workflow: author masks in Screph, execute them in CNC Runtime."""
from hashlib import sha256
from pathlib import Path
import time
import sys
import cv2
import numpy as np
from application_test_lab.ros_film.workflow_actions import NativeQtActions,NativePanelFocus
from application_test_lab.journeys.local_tasks import worker
from . import MODULE_DEMO_ID
from .demo import setup
from .module_workflow import select_workspace,workflow as runtime_workflow,check
from .screph_source import publish_processing


def consume(processing):
    from cnc_runtime.vision_processor import inspect_processor
    from cnc_runtime.processor_pipeline import ProcessorPipeline
    from cnc_runtime.screph_bridge import frame_hash
    from cnc_runtime.multi import profile
    from cnc_runtime.vision import revision,Parameters
    frame=cv2.imread(processing['stock']['input'])
    entries=[]
    for role,row in processing.items():
        manifest,digest,_=inspect_processor(row['package'])
        port=next(p['key'] for p in manifest['outputs'] if p['kind']=='mask')
        entries.append(dict(package=row['package'],digest=digest,python=sys.executable,approved=True,
                            bindings={port:{'role':role}},parameters=manifest.get('parameters',{})))
    p=profile();p.recognition={'mode':'processors','processors':entries}
    p.nesting.update(mode='per_stock',source=1,arc=0,circle=0,cross=0)
    p.placement_angles_deg=[0.,90.,180.,270.]
    pipeline=ProcessorPipeline(entries)
    try:
        identity=dict(source='synthetic',session='cv-first-qualification',sequence=1,
            captured_ns=time.monotonic_ns(),clock_domain='host_monotonic_ns',frame_digest=frame_hash(frame),
            shape=list(frame.shape),profile_digest=revision(p,Parameters(**p.params)))
        actual=pipeline.process_frame(frame,identity)
        equal={}
        for role,row in processing.items():
            expected=np.load(row['mask_file'],allow_pickle=False)
            if expected.shape!=frame.shape[:2]:
                full=np.zeros(frame.shape[:2],np.uint8);x,y,w,h=row['roi'];full[y:y+h,x:x+w]=expected;expected=full
            equal[role]=bool(np.array_equal(expected,actual.layers[role]))
        if not all(equal.values()):raise AssertionError('Exported masks changed: '+str(equal))
        return p,{'ready':actual.document['ready'],'exact_masks':equal,
                  'publishers':actual.document['processors'],'outputs':actual.document['ports']}
    finally:pipeline.close()


def workflow(ex):
    root=Path(__file__).resolve().parents[2]
    ex.parameters['vision_first']=True
    sources={str(p.relative_to(root)):sha256(p.read_bytes()).hexdigest() for p in (root/'cnc_runtime').glob('*.py')}
    host=[Path(__file__),Path(__file__).with_name('screph_source.py'),Path(__file__).with_name('module_workflow.py'),Path(__file__).with_name('illustration.py'),Path(__file__).with_name('presentation.py'),Path(__file__).with_name('popup_presentation.py'),
          root/'screen_selector/cv/methods/color/method.py',root/'screen_selector/cv/code_export/panel_capture.py',
          root/'screen_selector/cv/code_export/emitter.py',root/'screen_selector/cv/code_export/portable_trace.py']
    ex.final_evidence.update(module_sources=sources,host_source_hashes={str(p.relative_to(root)):sha256(p.read_bytes()).hexdigest() for p in host},
                            embedded_agent_requests=0,workflow_flags={'vision_first':True})
    if ex.scenario_id==MODULE_DEMO_ID:yield from setup(ex,sources)
    ex.panel_focus=NativePanelFocus(ex)
    actions=ex.presentation if hasattr(ex,'recording') else NativeQtActions(ex)
    yield from select_workspace(ex,actions)
    from cnc_runtime.multi import render
    photo=ex.output/'camera-scene.png';frame,truth=render()
    if not cv2.imwrite(str(photo),frame):raise OSError('Cannot save the synthetic source')
    ex.final_evidence['synthetic_scene']=truth
    presets={
        'work_area':dict(h_min=0,h_max=180,s_min=0,s_max=255,v_min=0,v_max=255,open_k=0,close_k=0,contour_area_min=0),
        'stock':dict(h_min=5,h_max=40,s_min=10,s_max=145,v_min=165,v_max=255,open_k=7,close_k=0,contour_area_min=500),
        'fixture':dict(h_min=90,h_max=130,s_min=170,s_max=255,v_min=35,v_max=255,open_k=0,close_k=3,contour_area_min=12),
        # No separate exclusion objects in this example. The explicit empty
        # publisher is valid; stock-mask holes are enabled later through UI.
        'exclusion':dict(h_min=180,h_max=180,s_min=0,s_max=255,v_min=0,v_max=255,open_k=0,close_k=0,contour_area_min=0),
    }
    processing={}
    for role,params in presets.items():
        processing[role]=yield from publish_processing(ex,photo,params,role=role,empty=role=='exclusion')
    p,evidence=yield from worker(ex,lambda:consume(processing),operation='cnc.execute_authored_processing',timeout_seconds=45)
    check(ex,'All four authored masks execute unchanged in CNC Runtime',True,all(evidence['exact_masks'].values()))
    ex.prepared_cnc_profile=p;ex.final_evidence['executed_processing']=evidence
    from cnc_runtime.nesting import catalog
    ex.prepared_cnc_source=catalog('',{'arc_width':48.,'arc_radius':18.})['arc']
    yield from runtime_workflow(ex)
    from .illustration import workflow as illustration
    yield from illustration(ex)
    from .screenshots import flush
    yield from flush(ex)
    ex.final_evidence['qualification']='cv_authoring_to_cnc_runtime_windows_synthetic_verified'
