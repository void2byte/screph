"""Scattered products compact algorithmically without changing CAM or anchors."""
import hashlib
import threading
from dataclasses import asdict
import numpy as np
import pytest
from cnc_runtime import placement
from cnc_runtime.calibration import demo_profile
from cnc_runtime.compaction import compact, area
from cnc_runtime.nesting import cam, verify_filled
from cnc_runtime.toolpath import parse
from cnc_runtime.vision import Pose


def scene(angle=0):
    profile=demo_profile()
    profile.calibration.check_pixels=[[100,100],[700,100],[100,500]]
    profile.calibration.check_machine=[[25,125],[175,125],[25,25]]
    pose=Pose(100,75,0,120,80,[[40,35],[160,35],[160,115],[40,115]])
    source=cam([(0,0),(12,0),(12,8),(0,8),(0,0)])
    rows=[]
    for index,local in enumerate([[-38,-25,angle],[25,15,angle]]):
        rows.append(dict(instance_id=f'source-{index}',stock_id=1,type_id='source',source=source,
            source_sha256=hashlib.sha256(source.encode()).hexdigest(),area_estimate_mm2=96,
            pose=asdict(pose),placement={'local':local},path=placement.placed(parse(source),local).source))
    return rows,[pose],profile,np.zeros((600,800),np.uint8)


@pytest.mark.parametrize('angle',[0,30])
def test_compact_group_preserves_orientation_and_cam(angle):
    rows,poses,profile,obstacle=scene(angle)
    verify_filled(rows,poses,profile,obstacle,1,1,2)
    result,report=compact(rows,poses,profile,obstacle,1,1,2,threading.Event())
    assert area(result)<area(rows)*.5
    assert report['tested']<=report['budget'] and report['moved']
    for before,after in zip(rows,result):
        assert before['source']==after['source'] and before['stock_id']==after['stock_id']
        assert before['placement']['local'][2]==after['placement']['local'][2]
        placement.check_fixed(parse(after['path']),poses[0],poses[0],profile,obstacle,1,1)
    verify_filled(result,poses,profile,obstacle,1,1,2)


def test_manual_anchor_and_obstacle_are_respected():
    rows,poses,profile,obstacle=scene()
    profile.nesting['manual']={rows[0]['instance_id']:{'pinned':True}}
    obstacle[230:340,350:430]=255
    result,_=compact(rows,poses,profile,obstacle,1,1,2,threading.Event())
    assert result[0]==rows[0]
    assert area(result)<area(rows)
    verify_filled(result,poses,profile,obstacle,1,1,2)


def test_compaction_cancellation_and_zero_budget():
    rows,poses,profile,obstacle=scene()
    stop=threading.Event();stop.set()
    with pytest.raises(ValueError,match='отменена'):
        compact(rows,poses,profile,obstacle,1,1,2,stop)
    result,report=compact(rows,poses,profile,obstacle,1,1,2,threading.Event(),budget=0)
    assert result==rows and report['tested']==0


def test_product_web_is_independent_of_fixture_clearance():
    rows,poses,profile,obstacle=scene()
    # 4.5 mm between centerline contours: tool diameter 2 mm plus raster reserve.
    for row,local in zip(rows,([0,0,0],[16.5,0,0])):
        row['placement']['local']=local;row['path']=placement.placed(parse(row['source']),local).source
    verify_filled(rows,poses,profile,obstacle,1,5,0)
    with pytest.raises(ValueError,match='пересекаются'):
        verify_filled(rows,poses,profile,obstacle,1,5,4)
    obstacle[300,450]=255
    with pytest.raises(ValueError,match='пересекаются'):
        verify_filled(rows,poses,profile,obstacle,1,5,0)
