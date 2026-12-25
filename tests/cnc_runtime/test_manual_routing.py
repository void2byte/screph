import copy,threading,math
import numpy as np
import pytest
from cnc_runtime.multi import Batch,profile,render,SOURCE
from cnc_runtime.vision import detect,Parameters,revision
from cnc_runtime.nesting import catalog,pack,stock_key,settings
from cnc_runtime.routing import plan,seconds,DEFAULT,endpoints
from cnc_runtime.toolpath import parse
from dataclasses import asdict
from types import SimpleNamespace

@pytest.fixture(scope='module')
def scene():
 p=profile();f,_=render();o=detect(f,p,Parameters(**p.params),sequence=1)
 return p,o

def test_dimensions_and_contract():
 lib=catalog(SOURCE,dict(circle_diameter=20,arc_width=35,arc_radius=9,cross_size=24,cross_arm=8))
 assert lib['source']==SOURCE
 assert parse(lib['circle']).bounds()[1][0]-parse(lib['circle']).bounds()[0][0]==pytest.approx(20)
 assert 'I0 J9' in lib['arc']
 with pytest.raises(ValueError):catalog(SOURCE,dict(cross_size=2,cross_arm=3))
 with pytest.raises(ValueError):settings({'garbage':True})

def test_manual_validation_pin_identity_and_export(scene):
 p,o=copy.deepcopy(scene);p.nesting.update(arc=1,circle=0,cross=0)
 rows,summary=pack(o.candidates,p,o.obstacle_mask,1,2,SOURCE,threading.Event());item=rows[0];pose=o.candidates[item['stock_id']-1]
 identity=Batch.identity(o)
 edit=dict(stock_key=stock_key(pose),source_sha256=item['source_sha256'],local=item['placement']['local'],pinned=True,identity=identity)
 p.nesting['manual']={item['instance_id']:edit};original=item['path']
 for algorithm in ('first_fit','best_fit','multistart'):
  p.nesting['algorithm']=algorithm
  rows,_=pack(o.candidates,p,o.obstacle_mask,1,2,SOURCE,threading.Event());assert rows[0]['path']==original
  assert rows[0]['stock_id']==item['stock_id']
 edit['local']=[10000,10000,0]
 with pytest.raises(ValueError):pack(o.candidates,p,o.obstacle_mask,1,2,SOURCE,threading.Event())
 edit['local']=item['placement']['local'];edit['stock_key']='lost'
 with pytest.raises(ValueError,match='correspondence'):pack(o.candidates,p,o.obstacle_mask,1,2,SOURCE,threading.Event())

def test_camera_revision_independent_of_authoring(scene):
 p,o=copy.deepcopy(scene);before=revision(p,Parameters(**p.params));p.nesting.update(dimensions={'circle_diameter':20},route={'strategy':'improved'})
 assert revision(p,Parameters(**p.params))==before
 p.params['value_min']+=1;assert revision(p,Parameters(**p.params))!=before

def test_directed_route_and_kinematics(scene):
 p,o=scene;poses=o.candidates
 items=[dict(instance_id=str(i),stock_id=1,path=f'G21 G90 G17 G91.1\nG0 X{x} Y{y} Z8\nG1 Z-1 F300\nG1 X{x+17} Y{y+3}\nG0 Z8\nM2\n') for i,(x,y) in enumerate([(0,0),(80,0),(5,40),(70,35)])]
 nearest,m=plan(items,poses,{'strategy':'nearest'},30,0,threading.Event())
 improved,n=plan(items,poses,{'strategy':'improved'},30,0,threading.Event())
 assert n['rapid_estimate_s']<=m['rapid_estimate_s']+1e-9
 a,b=endpoints(items[0],poses,0);assert not np.array_equal(a,b)
 slow={**DEFAULT,'velocity':[1,100,30]};_,v=plan(items,poses,slow,30,0,threading.Event());assert v['rapid_estimate_s']>m['rapid_estimate_s']
 assert seconds([0,0,0],[3,0,0],DEFAULT)==pytest.approx(.2)
 assert seconds([0,0,0],[100,0,0],DEFAULT)==pytest.approx(1+1/3)
 for strategy in ('original','rows_x','rows_y'):assert len(plan(items,poses,{'strategy':strategy},30,0,threading.Event())[0])==4

def test_batch_export_order_cache_and_complete_partial(scene):
 import time
 p,o=copy.deepcopy(scene);p.nesting.update(arc=1,circle=1,cross=0,route={'strategy':'rows_y'})
 # The limit is shared by four solver variants; the default leaves each too little on a busy computer.
 p.nesting['solver_seconds']=12
 b=Batch();b.anchor=copy.deepcopy(o.candidates);b.last=o;b.count=4;o.revision=revision(p,Parameters(**p.params))
 f=b.prepare(p);assert f['manifest']['packing']['status']=='complete'
 assert f['program'].splitlines()[3].startswith('G0 Z')
 from cnc_runtime.batch_export import validate_program
 validate_program(f['program']);b.validate(f,p,require_fresh=False)
 for item in f['manifest']['items']:
  expected=np.asarray(parse(item['path']).transformed(b.anchor[item['stock_id']-1]));expected[:,2]+=p.calibration.working_z('stock_top')
  np.testing.assert_allclose(item['world_points'],expected,rtol=0,atol=1e-9)
 assert sorted(set(f['owners']))==list(range(1,len(f['manifest']['items'])+1))
 first=copy.deepcopy(f);second=b.prepare(p);assert first['program']==second['program'] and first['sha256']==second['sha256']
 assert b.routing_cache is not None
 p.nesting.update(arc=50,circle=50,cross=50,budget=10)
 o.revision=revision(p,Parameters(**p.params));f=b.prepare(p)
 assert f['manifest']['packing']['status']=='partial' and f['manifest']['packing']['unplaced']

@pytest.mark.parametrize('started,finished,expected',[(20,24,'solved'),(2,40,'limit'),(90,91,'limit')])
def test_solver_time_limit_starts_with_the_solver_not_with_its_process(monkeypatch,started,finished,expected):
 from cnc_runtime import solver
 clock=[0.];events=[(started,None),(finished,{'rows':[]})]
 class Receiver:
  def poll(self,_timeout):
   clock[0]+=1;return bool(events) and clock[0]>=events[0][0]
  def recv(self):return events.pop(0)[1]
  def close(self):pass
 class Process:
  alive=True
  def __init__(self,**_options):pass
  def start(self):pass
  def is_alive(self):return self.alive
  def join(self,_seconds):pass
  def terminate(self):self.alive=False
  def close(self):pass
 context=SimpleNamespace(Pipe=lambda _duplex:(Receiver(),SimpleNamespace(close=lambda:None)),Process=Process)
 monkeypatch.setattr(solver.mp,'get_context',lambda _method:context)
 monkeypatch.setattr(solver,'time',SimpleNamespace(monotonic=lambda:clock[0]))
 if expected=='solved':assert solver.solve({'seconds':1},threading.Event())=={'rows':[]}
 else:
  with pytest.raises(ValueError,match='превышен лимит времени'):solver.solve({'seconds':1},threading.Event())
  assert clock[0]<finished

def test_axis_kinematics_changes_selected_order():
 from types import SimpleNamespace
 poses=[SimpleNamespace(x=0,y=0,angle=0)]
 items=[dict(instance_id=str(i),stock_id=1,path=f'G21 G90 G17 G91.1\nG0 X{x} Y{y} Z8\nG1 Z-1 F300\nG1 X{x+1} Y{y}\nG0 Z8\nM2\n') for i,(x,y) in enumerate([(80,0),(0,80)])]
 xslow={'strategy':'nearest','velocity':[1,100,30]};yslow={'strategy':'nearest','velocity':[100,1,30]}
 a,_=plan(items,poses,xslow,30,0,threading.Event());b,_=plan(items,poses,yslow,30,0,threading.Event())
 assert a[0]['instance_id']!=b[0]['instance_id']

 # Axis acceleration alone also changes the selected next endpoint.
 ax={'strategy':'nearest','acceleration':[1,300,100]};ay={'strategy':'nearest','acceleration':[300,1,100]}
 assert plan(items,poses,ax,30,0,threading.Event())[0][0]['instance_id']!=plan(items,poses,ay,30,0,threading.Event())[0][0]['instance_id']
