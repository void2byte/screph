"""Repeat CAM once per observed blank, without invoking a nesting solver."""
import threading
from dataclasses import asdict
import cv2
import numpy as np
import pytest
from cnc_runtime.calibration import demo_profile
from cnc_runtime.vision import Pose
from cnc_runtime import nesting
from cnc_runtime.toolpath import parse


def scene():
    p=demo_profile();p.nesting={'mode':'per_stock'};p.placement_angles_deg=[0.]
    p.calibration.check_pixels=[[100,100],[700,100],[100,500]]
    p.calibration.check_machine=[[25,125],[175,125],[25,25]]
    poses=[Pose(x,75,a,50,40,cv2.boxPoints(((x,75),(50,40),a)).tolist()) for x,a in ((50,0),(140,30))]
    return p,poses,nesting.cam([(0,0),(12,0),(12,8),(0,8),(0,0)])


def test_per_stock_preserves_cam_and_obeys_excluded_area(monkeypatch):
    monkeypatch.setattr('cnc_runtime.solver.pack',lambda *a:pytest.fail('Nesting must not run'))
    p,poses,source=scene();obstacle=np.zeros((600,800),np.uint8)
    rows,summary=nesting.pack(poses,p,obstacle,1,1,source,threading.Event())
    assert summary['requested']=={'source':2} and summary['placed']=={'source':2}
    assert [r['stock_id'] for r in rows]==[1,2]
    for row in rows:
        assert row['source']==source and row['placement']['local'][2]==0
        row['pose']=asdict(poses[row['stock_id']-1])
        assert np.allclose(np.linalg.norm(np.diff(parse(source).points,axis=0),axis=1),
                           np.linalg.norm(np.diff(parse(row['path']).points,axis=0),axis=1),atol=1e-5)
    nesting.verify_filled(rows,poses,p,obstacle,1,1,summary['settings']['gap_mm'])
    obstacle[:,:400]=255
    rows,summary=nesting.pack(poses,p,obstacle,1,1,source,threading.Event())
    assert [r['stock_id'] for r in rows]==[2]
    assert summary['status']=='partial' and summary['unplaced'][0]['stock_id']==1


def test_per_stock_cancellation_and_manual_identity():
    p,poses,source=scene();obstacle=np.zeros((600,800),np.uint8)
    stop=threading.Event();stop.set()
    with pytest.raises(ValueError,match='отменена'):nesting.pack(poses,p,obstacle,1,1,source,stop)
    p.nesting['manual']={'source-1':dict(stock_key='different',source_sha256='different',local=[0,0,0],pinned=True,identity=[])}
    with pytest.raises(ValueError,match='correspondence lost'):nesting.pack(poses,p,obstacle,1,1,source,threading.Event())


def test_rotates_only_stock_that_needs_it():
    p,poses,_=scene();p.placement_angles_deg=[0,90];p.nesting['budget']=2000
    source=nesting.cam([(0,0),(42,0),(42,8),(0,8),(0,0)])
    poses[0]=Pose(50,75,0,70,40,cv2.boxPoints(((50,75),(70,40),0)).tolist())
    poses[1]=Pose(140,75,0,40,70,cv2.boxPoints(((140,75),(40,70),0)).tolist())
    rows,_=nesting.pack(poses,p,np.zeros((600,800),np.uint8),1,1,source,threading.Event())
    assert [r['placement']['local'][2] for r in rows]==[0,90]
