"""Pinned native irregular solver boundary. Native lifetime belongs to preparation."""
import math,time,hashlib,copy,multiprocessing as mp
import cv2
import numpy as np
VERSION='0.1.1184'
# A loaded computer starts the solver process slowly; this does not use up the solving time.
STARTUP_SECONDS=60
FLAGS=('tree_search','sequential_value_correction','sequential_single_knapsack','column_generation','local_search','milp_raster','dichotomic_search','tree_search_periodic_packing')
def readiness():
 try:
  from importlib.metadata import version
  if version('packingsolver')!=VERSION:raise ValueError('requires packingsolver=='+VERSION)
  import packingsolver.irregular as ps
  for f in FLAGS:getattr(ps.OptimizeParameters(),'use_'+f)
  return True,'PackingSolver '+VERSION
 except Exception as e:return False,str(e)
def strategies(n,objective):
 return ['tree_search']+(['svc'] if n>1 and objective!='fill' else [])
def _native(conn,data):
 try:
  import packingsolver.irregular as ps
  conn.send(None)
  b=ps.InstanceBuilder();b.set_objective(getattr(ps.Objective,data['objective']))
  b.set_item_item_minimum_spacing(data['spacing'])
  if data['objective']=='BinPackingWithLeftovers':b.set_leftover_mode(getattr(ps.LeftoverMode,data['edge']))
  for stock in data['bins']:
   bid=b.add_bin_type(ps.build_shape(stock['polygon']),copies=1,item_bin_minimum_spacing=data['clearance'])
   for defect in stock['defects']:
    did=b.add_defect(bid,0,ps.ShapeWithHoles(ps.build_shape(defect['polygon'])))
    b.set_item_defect_minimum_spacing(bid,did,defect['spacing'])
  for item in data['types']:
   b.add_item_type(ps.build_shape(item['polygon']),copies=item['copies'],copies_min=0 if data['objective']=='Knapsack' else item['copies'],profit=1.,allowed_rotations=[(a,a,False) for a in data['angles']])
  instance=b.build();p=ps.OptimizeParameters()
  for f in FLAGS:setattr(p,'use_'+f,False)
  p.use_tree_search=data['algorithm']=='tree_search';p.use_sequential_value_correction=data['algorithm']=='svc'
  p.time_limit=data['seconds'];p.memory_limit_megabytes=256;p.verbosity_level=0
  p.optimization_mode=ps.OptimizationMode.NotAnytimeDeterministic
  p.not_anytime_tree_search_queue_size=128;p.not_anytime_sequential_value_correction_number_of_iterations=8
  result=ps.optimize(instance,p);solution=result.solution
  rows=[]
  for i in range(solution.number_of_different_bins()):
   stock=solution.bin(i)
   for item in stock.items:rows.append([stock.bin_type_id,item.item_type_id,item.bl_corner.x,item.bl_corner.y,item.angle,item.mirror])
  conn.send({'rows':rows,'output':result.to_json(),'certificate':solution.to_json(),'flags':{f:getattr(p,'use_'+f) for f in FLAGS}})
 except BaseException as e:conn.send({'error':str(e)})
 finally:conn.close()
def solve(data,cancel):
 ctx=mp.get_context('spawn');parent,child=ctx.Pipe(False);process=ctx.Process(target=_native,args=(child,data),name='CNC-PackingSolver')
 process.start();child.close();deadline=time.monotonic()+STARTUP_SECONDS
 result=None
 try:
  while result is None:
   if parent.poll(.05):
    result=parent.recv()
    if result is None:deadline=time.monotonic()+data['seconds']+5
    continue
   if cancel.is_set():raise ValueError('Расчёт PackingSolver отменён')
   if time.monotonic()>deadline:raise ValueError('PackingSolver: превышен лимит времени')
   if not process.is_alive():raise ValueError('PackingSolver завершился без сертификата')
  if cancel.is_set():raise ValueError('Расчёт PackingSolver отменён')
  if 'error' in result:raise ValueError('PackingSolver: '+result['error'])
  return finite_certificate(result)
 finally:
  # Drain normal completion before cancellation escalation.
  process.join(.5)
  if process.is_alive():process.terminate()
  process.join(2)
  if process.is_alive():
   process.kill()
   while process.is_alive():process.join(.1)
  parent.close()
  process.close()
def finite_certificate(value):
 if isinstance(value,float) and not math.isfinite(value):return None
 if isinstance(value,dict):return {k:finite_certificate(v) for k,v in value.items()}
 if isinstance(value,(list,tuple)):return [finite_certificate(v) for v in value]
 return value
def polygon(points):
 q=np.asarray(points,float).reshape(-1,2)
 if len(q)>1:q=q[np.r_[True,np.linalg.norm(np.diff(q,axis=0),axis=1)>1e-8]]
 if len(q)>1 and np.linalg.norm(q[0]-q[-1])<1e-7:q=q[:-1]
 if len(q)<3 or len(q)>1024 or not np.isfinite(q).all() or abs(cv2.contourArea(q.astype(np.float32)))<.01:raise ValueError('Недостоверный полигон (3…1024 вершины)')
 if cv2.contourArea(q.astype(np.float32),oriented=True)<0:q=q[::-1]
 # Native shape kernels require a simple boundary. Reject crossing/touching
 # non-adjacent edges instead of handing undefined geometry to C++.
 for i in range(len(q)):
  a,b=q[i],q[(i+1)%len(q)]
  for j in range(i+2,len(q)):
   if i==0 and j==len(q)-1:continue
   c,d=q[j],q[(j+1)%len(q)]
   if np.any(np.maximum(np.minimum(a,b),np.minimum(c,d))>np.minimum(np.maximum(a,b),np.maximum(c,d))+1e-8):continue
   cross=lambda u,v:float(u[0]*v[1]-u[1]*v[0])
   if cross(b-a,c-a)*cross(b-a,d-a)<=1e-12 and cross(d-c,a-c)*cross(d-c,b-c)<=1e-12:raise ValueError('Контур изделия пересекает или касается сам себя')
 return q.tolist()
def pack(poses,profile,obstacle,radius,margin,source,cancel):
 from . import nesting as n,placement
 from .toolpath import parse
 from dataclasses import asdict
 start=time.monotonic();s=n.settings(profile.nesting);ok,reason=readiness()
 if not ok:raise ValueError('PackingSolver недоступен: '+reason)
 available=strategies(len(poses),s['objective'])
 if s['algorithm'] not in available:raise ValueError('Выбранный алгоритм недоступен для этих заготовок/цели; доступно: '+', '.join(available))
 library=n.catalog(source,s.get('dimensions'));blocked=n.blockers(profile,obstacle);fixed=[];remaining={k:[i+1 for i in range(s[k])] for k in library}
 for key,edit in s.get('manual',{}).items():
  kind,num=key.rsplit('-',1);num=int(num)
  if kind not in remaining or num not in remaining[kind]:raise ValueError('Manual instance outside order')
  match=[j for j,p in enumerate(poses) if n.stock_key(p)==edit['stock_key']]
  if len(match)!=1 or edit['source_sha256']!=hashlib.sha256(library[kind].encode()).hexdigest():raise ValueError('Manual stock/source correspondence lost')
  j=match[0];local=placement.placed(parse(library[kind]),edit['local']);placement.check_fixed(local,poses[j],poses[j],profile,obstacle,radius,margin)
  fixed.append(dict(instance_id=key,stock_id=j+1,type_id=kind,source=library[kind],source_sha256=edit['source_sha256'],placement={'local':edit['local']},path=local.source,pose=asdict(poses[j])))
  remaining[kind].remove(num)
 n.verify_filled(fixed,poses,profile,obstacle,radius,margin,s['gap_mm'])
 # Worst stock envelope accuracy, plus measured raster allowance in physical units.
 clear=0.;pair_clear=0.;bins=[]
 for j,pose in enumerate(poses):
  a=math.radians(pose.angle);axes=np.array([[math.cos(a),-math.sin(a)],[math.sin(a),math.cos(a)]])
  corners=(np.asarray(pose.corners)-[pose.x,pose.y])@axes
  envelope=copy.copy(parse(library['arc']));envelope.points=np.column_stack([corners,np.zeros(len(corners))]).tolist()
  pixel=profile.calibration.transform([[0,0],[1,0],[0,1]])
  allowance=4*max(np.linalg.norm(pixel[1]-pixel[0]),np.linalg.norm(pixel[2]-pixel[0]))+.5
  c=placement.clearance(profile,pose,envelope,radius,margin+placement.stability_reserve(pose))+allowance
  clear=max(clear,c)
  pair_clear=max(pair_clear,radius+allowance)
  # Clip each connected obstacle to this finite stock. Hulls over-approximate
  # forbidden components; original safety masks still own acceptance.
  mask=np.zeros(obstacle.shape,np.uint8)
  cv2.fillPoly(mask,[np.rint(profile.calibration.transform(pose.corners,True)).astype(np.int32)],255)
  clipped=cv2.bitwise_and(blocked,mask)
  contours,_=cv2.findContours(clipped,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)
  defects=[]
  for contour in contours:
   if cv2.contourArea(contour)<1:continue
   q=profile.calibration.transform(cv2.convexHull(contour).reshape(-1,2));q=(q-[pose.x,pose.y])@axes
   defects.append({'polygon':polygon(q),'spacing':c})
  for item in fixed:
   if item['stock_id']==j+1:
    fixed_path=parse(item['path']);kinds=placement.motion_kinds(fixed_path);points=np.asarray(fixed_path.points)[:,:2]
    contour=[points[i] for i in range(len(points)) if (i<len(kinds) and kinds[i]) or (i and kinds[i-1])]
    defects.append({'polygon':polygon(contour),'spacing':2*(radius+allowance)+s['gap_mm']})
  bins.append({'polygon':polygon(corners),'defects':defects,'stock_key':n.stock_key(pose)})
 types=[]
 for kind,ids in remaining.items():
  if not ids:continue
  path=parse(library[kind]);kinds=placement.motion_kinds(path);points=np.asarray(path.points)[:,:2]
  contour=[points[i] for i in range(len(points)) if (i<len(kinds) and kinds[i]) or (i and kinds[i-1])]
  types.append({'kind':kind,'polygon':polygon(contour),'copies':len(ids)})
 data={'bins':bins,'types':types,'angles':([0.] if s.get('solver_zero_only') else sorted(set(profile.placement_angles_deg),key=lambda a:(abs(a),a))), 'spacing':2*pair_clear+s['gap_mm'],'clearance':clear,'algorithm':s['algorithm'],'objective':{'order':'VariableSizedBinPacking','leftover':'BinPackingWithLeftovers','fill':'Knapsack'}[s['objective']],'edge':s['leftover_edge'],'seconds':s['solver_seconds']}
 result=solve(data,cancel) if types else {'rows':[],'certificate':{},'output':{},'flags':{}}
 if types and not result['rows'] and data['objective']!='Knapsack' and data['algorithm']=='tree_search':
  # Full-order objectives can return no placement at all when the order is
  # infeasible. Explicitly search a partial order with the SAME engine, and
  # retain both certificates; never present it as full order completion.
  full=result
  data={**data,'objective':'Knapsack'}
  result=solve(data,cancel)
  result['full_order_attempt']=full
  result['partial_order_search']=True
 items=fixed[:];rejected=[]
 for stock,tid,x,y,angle,mirror in result['rows']:
  kind=types[tid]['kind'];local=[x,y,angle]
  if mirror or not any(abs(angle-a)<1e-6 for a in data['angles']):raise ValueError('Solver violated orientation')
  if not remaining[kind]:raise ValueError('Solver exceeded order')
  index=remaining[kind][0];path=placement.placed(parse(library[kind]),local)
  item=dict(instance_id=f'{kind}-{index}',stock_id=stock+1,type_id=kind,source=library[kind],source_sha256=hashlib.sha256(library[kind].encode()).hexdigest(),placement={'local':local},path=path.source,pose=asdict(poses[stock]))
  try:
   placement.check_fixed(parse(item['path']),poses[stock],poses[stock],profile,obstacle,radius,margin)
   n.verify_filled(items+[item],poses,profile,obstacle,radius,margin,s['gap_mm'])
  except ValueError as e:rejected.append(str(e));continue
  remaining[kind].pop(0);items.append(item)
 areas={k:abs(cv2.contourArea(np.ascontiguousarray(np.asarray(parse(v).points,np.float32)[:,:2]))) for k,v in library.items()}
 for item in items:item['area_estimate_mm2']=areas[item['type_id']]
 used=set(i['stock_id'] for i in items);area=sum(i['area_estimate_mm2'] for i in items);stockarea=sum(poses[i-1].length*poses[i-1].width for i in used)
 summary=dict(settings=s,catalog={k:{'source':v,'source_sha256':hashlib.sha256(v.encode()).hexdigest(),'bounds_mm':parse(v).bounds()} for k,v in library.items()},status='partial' if any(remaining.values()) else 'complete',requested={k:s[k] for k in library},placed={k:s[k]-len(remaining[k]) for k in library},unplaced=[{'type_id':k,'instance_id':f'{k}-{i}','reason':'No validated placement within finite stock and search budget'} for k,ids in remaining.items() for i in ids],product_area_estimate_mm2=area,stock_area_mm2=stockarea,utilization_estimate=area/stockarea if stockarea else 0,used_stocks=len(used),elapsed_s=time.monotonic()-start,tested=len(result['rows']),area_note='Filled sampled polygon area / area of used finite stocks',global_optimum=False,solver_version=VERSION,solver_input=data,solver_output=result,validation_rejections=rejected,conservative_allowance_mm=clear)
 return items,summary
