import copy
import time
import cv2
import numpy as np
import pytest
from cnc_runtime.multi import Batch,profile,render
from cnc_runtime.vision import Parameters,detect
from cnc_runtime.exclusion_zones import SafetyMask


def test_camera_boundary_jitter_keeps_original_safe_envelope_and_cannot_drift():
    p=profile();frame,_=render();raw=detect(frame,p,Parameters(**p.params))
    batch=Batch()
    def feed(seq,shift=0.,pixels=0):
        obs=copy.deepcopy(raw);obs.sequence=seq;obs.timestamp=time.monotonic()+seq*.001
        for pose in obs.candidates:
            pose.x+=shift;pose.corners=(np.asarray(pose.corners)+[shift,0]).tolist()
        m=obs.obstacle_mask
        fixture=np.roll(m.fixture,pixels,axis=1)
        obs.obstacle_mask=SafetyMask(fixture,m.material,m.outside,m.zones)
        batch.observe(obs,now=obs.timestamp)
        return obs
    feed(1);epoch=batch.epoch;frozen=batch.safety_key(batch.last)
    feed(2,.15,1);feed(3,.3,0);feed(4,.2,-1)
    assert batch.epoch==epoch and batch.count==4
    assert batch.safety_key(batch.last)==frozen
    assert batch.last.measured_candidates[0].x!=batch.last.candidates[0].x
    assert np.all(batch.last.obstacle_mask.fixture[raw.obstacle_mask.fixture>0]>0)
    feed(5,.6,0)
    assert batch.epoch>epoch and batch.count==1


def test_native_polygon_rejects_crossed_and_touching_boundaries():
    from cnc_runtime.solver import polygon
    assert len(polygon([[0,0],[4,0],[4,4],[0,4],[0,0]]))==4
    with pytest.raises(ValueError):polygon([[0,0],[4,0],[0,3],[4,4],[0,4]])
    with pytest.raises(ValueError):polygon([[0,0],[4,0],[2,0],[4,4],[0,4]])
