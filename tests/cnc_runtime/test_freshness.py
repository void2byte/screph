"""Freshness is dispatch authority, not cancellation of immutable calculation."""
import copy
import hashlib
import threading
import time
from concurrent.futures import ThreadPoolExecutor
import pytest
from cnc_runtime.multi import Batch,profile,render,SOURCE
from cnc_runtime.vision import detect,revision,Parameters

@pytest.fixture(scope="module")
def scene():
    p=profile();frame,_=render()
    o=detect(frame,p,Parameters(**p.params),sequence=1)
    return p,o

def feed(b,o,seq,age=0):
    time.sleep(age+.02) # Windows monotonic resolution and ordered acquisition across the gap
    o=copy.deepcopy(o);o.sequence=seq;o.timestamp=time.monotonic()-age
    b.observe(o);return o

def stable(o):
    b=Batch()
    for i in range(1,5):feed(b,o,i)
    return b

def test_real_calculation_survives_gap_and_exact_bytes(scene):
    p,o=scene;b=stable(o);snapshot=copy.deepcopy(b);epoch=b.epoch
    with ThreadPoolExecutor(1) as pool:
        future=pool.submit(snapshot.prepare,p)
        feed(b,o,5,2)
        assert b.epoch==epoch and not b.fresh()
        feed(b,o,6)
        f=future.result(timeout=60)
    assert b.epoch==epoch
    b.prepared=f
    assert f["sha256"]==hashlib.sha256(f["program"].encode()).hexdigest()
    program=f["program"]
    feed(b,o,7,2)
    with pytest.raises(ValueError,match="Старое"):b.validate(f,p)
    feed(b,o,8)
    assert b.validate(f,p)
    assert f["program"]==program
    changed=copy.deepcopy(p);changed.required_error_mm+=1
    with pytest.raises(ValueError,match="Профиль"):b.validate(f,changed)
    f=copy.deepcopy(f);f["program"]+=";mutated"
    with pytest.raises(ValueError,match="целостность"):b.validate(f,p)

@pytest.mark.parametrize("mutation",["move","invalid_stale","revision","source","clock_domain","order","fixture","nan"])
def test_changes_revoke_even_if_stale(scene,mutation):
    p,o=scene;b=stable(o);epoch=b.epoch
    changed=copy.deepcopy(o)
    if mutation=="move":changed.candidates[0].x+=1
    elif mutation=="invalid_stale":changed.candidates=[]
    elif mutation=="revision":changed.revision="new"
    elif mutation=="source":changed.source="new source"
    elif mutation=="clock_domain":changed.clock_domain="other"
    elif mutation=="nan":changed.candidates[0].x=float("nan")
    elif mutation=="fixture":changed.obstacle_mask[0,0]^=255
    elif mutation=="order":
        b.observe(copy.deepcopy(b.last));assert b.epoch>epoch;return
    feed(b,changed,5,2)
    assert b.epoch>epoch and b.prepared is None

def test_single_stock_real_packing(scene):
    p,o=scene;o=copy.deepcopy(o);o.candidates=o.candidates[:1]
    b=stable(o);assert b.count==4
    f=b.prepare(p)
    assert len(f["manifest"]["stocks"])==1
    b.last.timestamp=time.monotonic()
    assert b.validate(f,p)


def test_missing_fixture_heights_are_reported_by_name(scene):
    p,o=scene;b=stable(o);p=copy.deepcopy(p)
    p.clamp={}
    b.last.revision=revision(p,Parameters(**p.params))
    with pytest.raises(ValueError,match="Высота креплений не подтверждена"):b.prepare(p)
    assert b.prepared is None


def test_exact_channels_and_processor_source_identity(scene):
    from types import SimpleNamespace
    p,o=scene;b=stable(o);epoch=b.epoch
    o=copy.deepcopy(o)
    o.vision_map=SimpleNamespace(document={"identity":{"source":"camera-A","session":"restart","profile_digest":o.revision,"clock_domain":"host_monotonic_ns","shape":[800,1200,3]}})
    feed(b,o,5)
    assert b.epoch>epoch
    key=b.evidence_key()
    b.last.obstacle_mask.fixture[0,0]^=255
    assert b.evidence_key()!=key


def test_late_or_cancelled_preparation_cannot_install(scene):
    from types import SimpleNamespace
    from cnc_runtime.multi_ui import Window
    p,o=scene;b=stable(o)
    owner=SimpleNamespace(closing=False,batch=b,preparer=SimpleNamespace(cancel=threading.Event()))
    Window.prepared_result(owner,{"revision":"late"},None,b.epoch-1)
    assert b.prepared is None
    owner.preparer.cancel.set()
    Window.prepared_result(owner,{"revision":"cancelled"},None,b.epoch)
    assert b.prepared is None


def test_capture_restart_accepts_sequence_one_but_ignores_old_generation(scene):
    from types import SimpleNamespace
    from cnc_runtime.multi_ui import Window
    p,o=scene;b=stable(o)
    b.last.sequence=100
    b.revoke('Capture reconfigured')
    owner=SimpleNamespace(generation=4,seq=100,batch=b,latest_observation=b.last,
        closing=False,source_kind=None,p=p,update_source_label=lambda:None,
        worker=SimpleNamespace(configure=lambda *args:None))
    Window.configure_source(owner)
    assert owner.generation==5 and owner.seq==0
    assert b.last is None and owner.latest_observation is None and not b.fresh()
    Window.observed(owner,(4,None,o,'batch_demo',101))
    assert b.last is None
    current=feed(b,o,1)
    assert b.last is current and b.count==1 and b.fresh()
