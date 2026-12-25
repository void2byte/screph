"""Bounded multi-stock observation, immutable preparation and synthetic scene."""
import copy
import hashlib
import json
import math
import re
import time
import threading
from dataclasses import asdict
import cv2
import numpy as np
from . import scenes, placement
from .vision import Parameters, detect, revision
from .toolpath import parse, export_program
from .target_platform import target, validate_target, export_dialect

SOURCE = """G21 G90 G17 G91.1
G0 X0 Y0 Z8
G1 Z-1 F300
G1 X56.381557 Y20.521209
G3 X62.358282 Y33.338336 I-3.420201 J9.396926
G1 X-3.420201 Y9.396926
G1 X0 Y0
G0 Z8
M2
"""

def render(variant="normal",truth_only=False):
    # Author-owned geometry is renderer input only; detection still receives pixels.
    layout=json.loads((scenes.ROOT/"operator-three-fixture-layout.json").read_text(encoding="utf-8"))
    truth=copy.deepcopy(layout["cases"][variant])
    truth.update(purpose="synthetic",guides=layout["guides"],clamp_asset=layout["clamp_asset"],assets_sha256=layout["assets_sha256"])
    frame=None if truth_only else cv2.resize(cv2.imread(str(scenes.ROOT/"table-background-synthetic.png")),(1200,800))
    if not truth_only:
        for item in truth["poses"]:
            layer,_,_=scenes.layer("workpiece-transparent.png",(item["length"],item["width"]),(item["x"],item["y"]),item["angle"])
            frame=scenes.composite(frame,layer)
        for item in truth["fixtures"]:
            layer,_,_=scenes.layer(layout["clamp_asset"]["file"],item["size"],item["center"],item["angle"])
            frame=scenes.composite(frame,layer)
    return frame,truth

def profile():
    p=scenes.profile(.56,.2)
    p.nesting.update(source=0,arc=2,circle=3,cross=2)
    p.params.update(min_length=90,max_length=110,min_width=48,max_width=62,min_area=4200,max_area=6500,visible_boundary=.74,min_noise_pixels=500)
    p.clamp.update(min_length=8,max_length=40,min_width=3,max_width=12,min_area=20,max_area=300,min_aspect=1.3)
    p.calibration.stock_height_mm=0
    p.placement_angles_deg=[0.,90.]
    return p

def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True).encode()).hexdigest()

class Batch:
    def __init__(self, target_platform=None):
        self._target=target() if target_platform is None else validate_target(target_platform)
        self.anchor=None;self.last=None;self.count=0;self.epoch=0
        self.envelope=None
        self.revocations=[];self.prepared=None;self.reason="Ожидается партия";self.consumed=set();self.consumed_evidence={}
    @property
    def target(self):
        return dict(self._target)
    def set_target(self,value):
        value=validate_target(value)
        if value==self._target:return False
        self._target=value
        self.revoke("Платформа CNC изменена")
        return True
    def revoke(self,reason):
        self.revocations=(self.revocations+[{"at":time.monotonic(),"reason":reason}])[-200:]
        self.anchor=None;self.envelope=None;self.count=0;self.prepared=None;self.epoch+=1;self.reason=reason
    def fresh(self,now=None):
        now=time.monotonic() if now is None else now
        return self.last is not None and 0<=now-self.last.timestamp<=.8
    @staticmethod
    def identity(o):
        vm=getattr(o,"vision_map",None)
        identity=getattr(vm,"document",{}).get("identity",{})
        return [identity.get(k) for k in ("source","session","profile_digest","clock_domain","shape")]+[getattr(o,k,None) for k in ("source","clock_domain")]
    @staticmethod
    def safety_key(o):
        from .exclusion_zones import geometry_digest
        mask=o.obstacle_mask
        return [geometry_digest(mask)]+[hashlib.sha256(getattr(mask,k,mask).tobytes()).hexdigest() for k in ("fixture","material","outside")]
    def evidence_key(self):
        o=self.last
        return digest([o.revision,[asdict(p) for p in o.candidates],self.safety_key(o),self.identity(o)])
    def observe(self,obs,now=None):
        now=time.monotonic() if now is None else now
        if not 1<=len(obs.candidates)<=64 or obs.timestamp>now:
            self.revoke("Потеря, слияние или старый кадр");return False
        if any(r.startswith("Отказ:") for r in obs.reasons):
            self.revoke("Лишний/неопознанный объект");return False
        if any(not all(math.isfinite(v) for v in (p.x,p.y,p.angle,p.length,p.width)) or min(p.length,p.width)<=0 or not np.isfinite(p.corners).all() for p in obs.candidates):
            self.revoke("Невалидная геометрия");return False
        poses=sorted(obs.candidates,key=lambda p:(p.x,p.y))
        if self.anchor is not None and len(poses)==len(self.anchor):
            remaining=list(poses);matched=[]
            for anchor in self.anchor:
                distances=sorted((math.hypot(anchor.x-p.x,anchor.y-p.y),j) for j,p in enumerate(remaining))
                if len(distances)>1 and distances[1][0]-distances[0][0]<2:
                    self.revoke("Неоднозначное соответствие деталей");return False
                matched.append(remaining.pop(distances[0][1]))
            poses=matched
        obs.candidates=poses
        if self.last and (obs.sequence<=self.last.sequence or obs.timestamp<=self.last.timestamp):
            self.revoke("Нарушен порядок наблюдений");return False
        compatible=self.anchor is not None and len(poses)==len(self.anchor) and obs.revision==self.last.revision and self.identity(obs)==self.identity(self.last)
        if compatible:
            compatible=self.envelope is not None and self.envelope.accepts(obs)
        if not compatible:
            self.revoke("Партия изменилась; повторное подтверждение")
            self.anchor=copy.deepcopy(poses)
            from .observation_envelope import Envelope
            self.envelope=Envelope(obs)
        self.envelope.install(obs)
        self.last=obs
        if not self.fresh(now):
            self.reason="pending_fresh";return False
        self.count+=1
        self.reason="Партия подтверждена" if self.count>=4 else "Подтверждение кадров"
        return self.count>=4
    def prepare(self,p,height=0,radius=1,margin=2,safe_margin=10,source=SOURCE,cancel=None):
        dialect=export_dialect(self.target)
        cancel=cancel or threading.Event();preparation_started=time.monotonic()
        if height!=p.calibration.stock_height_mm:raise ValueError("Высота наблюдения не совпадает с настройкой камеры")
        if height or p.calibration.camera_model:p.calibration.qualify_height()
        settings=digest([p.to_dict(),height,radius,margin,safe_margin,source,self.target])
        z=p.calibration.working_z("stock_top")
        if self.count<4:raise ValueError(self.reason)
        if self.last.revision!=revision(p,Parameters(**p.params)):raise ValueError("Наблюдение получено с другими настройками камеры/высоты")
        if len(self.anchor)!=len(self.last.candidates):raise ValueError("Состав изменился")
        if not all(math.isfinite(v) and v>=0 for v in (height,radius,margin,safe_margin)):raise ValueError("Параметры")
        if safe_margin<=0:raise ValueError("Запас Z должен быть положительным")
        for edit in p.nesting.get("manual",{}).values():
            if edit["identity"]!=self.identity(self.last):raise ValueError("Manual source identity lost")
        if not p.clamp.get("height_known"):raise ValueError("Высота креплений не подтверждена")
        from .nesting import pack
        from .routing import plan
        safe=p.calibration.table_z_mm+max(height,p.clamp["height_max_mm"])+safe_margin
        # Exact immutable geometry/settings cache; objective weight is selection only.
        candidate_profile=copy.deepcopy(p);candidate_profile.nesting.pop('balance',None)
        key=digest([candidate_profile.to_dict(),self.anchor and [asdict(x) for x in self.anchor],self.safety_key(self.last),self.identity(self.last),source,radius,margin,safe,z])
        cached=getattr(self,'routing_cache',None)
        if cached is None or cached[0]!=key:
            candidates=[]
            from .solver import strategies
            selected=p.nesting.get('algorithm','auto')
            simple=p.nesting.get('mode')=='per_stock'
            algorithms=['first_fit'] if simple else strategies(len(self.anchor),p.nesting.get('objective','order')) if selected=='auto' else [selected]
            variants=[(a,z) for a in algorithms for z in ([True,False] if a in ('tree_search','svc') and 0 in p.placement_angles_deg and len(p.placement_angles_deg)>1 else [False])]
            errors=[]
            for algorithm,zero_only in variants:
                cp=copy.deepcopy(p);cp.nesting['algorithm']=algorithm
                if algorithm in ('tree_search','svc'):
                    cp.nesting['solver_zero_only']=zero_only
                    cp.nesting['solver_seconds']=max(.1,p.nesting.get('solver_seconds',3.)/len(variants))
                try:rows,summary=pack(self.anchor,cp,self.last.obstacle_mask,radius,margin,source,cancel)
                except ValueError as exc:
                    if cancel.is_set():raise
                    errors.append({"algorithm":algorithm,"zero_only":zero_only,"reason":str(exc)})
                    continue
                if not rows:continue
                for row in rows:row['pose']=asdict(self.anchor[row['stock_id']-1])
                from .nesting import verify_filled
                verify_filled(rows,self.anchor,p,self.last.obstacle_mask,radius,margin,summary['settings']['gap_mm'])
                from .material_metrics import measure
                summary.update(measure(rows,self.anchor,p,self.last.obstacle_mask,radius,margin,summary['settings']['gap_mm']))
                rows,metrics=plan(rows,self.anchor,p.nesting.get('route',{}),safe,z,cancel)
                candidates.append((rows,summary,metrics))
                if simple:continue
                from .compaction import compact
                grouped,report=compact(rows,self.anchor,p,self.last.obstacle_mask,radius,margin,
                                       summary['settings']['gap_mm'],cancel)
                if report['moved']:
                    compact_summary=copy.deepcopy(summary);compact_summary['compaction']=report
                    compact_summary.update(measure(grouped,self.anchor,p,self.last.obstacle_mask,radius,margin,summary['settings']['gap_mm']))
                    grouped,compact_metrics=plan(grouped,self.anchor,p.nesting.get('route',{}),safe,z,cancel)
                    candidates.append((grouped,compact_summary,compact_metrics))
            if cancel.is_set():raise ValueError('Cancelled')
            for candidate in candidates:candidate[1]["variant_failures"]=errors
            if not candidates and errors:raise ValueError("; ".join(e["reason"] for e in errors))
            self.routing_cache=(key,candidates)
        else:candidates=cached[1]
        if not candidates:raise ValueError('Заказ не помещается')
        from .candidate_selection import choose
        chosen=choose(candidates,p.nesting);packed,packing,route_metrics=copy.deepcopy(chosen)
        weight=p.nesting.get('balance',100)/100
        packing['elapsed_s']=time.monotonic()-preparation_started
        route_metrics.update(candidate_count=len(candidates),distinct_metrics=len({digest(c[2]) for c in candidates}),balance=weight,algorithm=packing['settings']['algorithm'],variants=[c[2] for c in candidates])
        if not packed:raise ValueError("Заказ не помещается")
        items=[];points=[];kinds=[];owners=[]
        safe=p.calibration.table_z_mm+max(height,p.clamp["height_max_mm"])+safe_margin
        lines=["(BATCH OFFLINE; INITIAL XY AND TOOL APPROACH UNKNOWN)","G21 G90 G17 G94","G54 G91.1" if dialect=="linuxcnc" else "G54","G0 Z%.6f"%safe]
        for i,instance in enumerate(packed,1):
            pose=self.anchor[instance["stock_id"]-1]
            if cancel.is_set():raise ValueError("Подготовка отменена")
            found=instance["placement"]
            local=parse(instance["path"])
            placement.check_fixed(local,pose,pose,p,self.last.obstacle_mask,radius,margin)
            world=np.asarray(local.transformed(pose));world[:,2]+=z
            if world[0,2]<z or world[-1,2]<z:raise ValueError("Небезопасный вход/выход")
            # Explicit retract BEFORE every XY transfer, then descend at fixed XY.
            start=[world[0,0],world[0,1],safe]
            if points:
                retract=[points[-1][0],points[-1][1],safe]
                points.append(retract);kinds.append(0);owners.append(i)
                lines.append("G0 Z%.6f"%safe)
            # First position is explicitly unknown; preview starts at safe XYZ.
            lines.append("G0 X%.6f Y%.6f Z%.6f"%tuple(start))
            if points:points.append(start);kinds.append(0);owners.append(i)
            else:points.append(start)
            body=export_program(local,pose,dialect,z,True)
            # Keep actual transformed arc segments and I/J from qualified exporter.
            bodylines=body.splitlines()
            for line in bodylines:
                if not line or line.startswith("(") or line in ("G21 G90 G17 G94","G54 G91.1","G54"):continue
                line=re.sub(r"\bM(?:30|2)(?:\.0+)?\b","",line).strip()
                if line:lines.append(line)
            local_kinds=placement.motion_kinds(local)
            for j,pt in enumerate(world):
                points.append(pt.tolist());kinds.append(0 if j==0 else local_kinds[j-1]);owners.append(i)
            items.append({**instance,"id":i,"pose":asdict(pose),"height":height,"world_points":world.tolist(),"world_program":body})
        lines+=["G0 Z%.6f"%safe,"M5","M9","M2"]
        points.append([points[-1][0],points[-1][1],safe]);kinds.append(0);owners.append(len(items))
        program="\n".join(lines)+"\n"
        # The restricted parser requires a known XYZ origin. Validate the explicit
        # unknown-XY Z-only prefix separately, then the complete known remainder.
        from .batch_export import validate_program
        validate_program(program,self.target)
        manifest={"schema":3,"target":copy.deepcopy(self.target),"units":"mm","profile_data":p.to_dict(),"angles_deg":list(p.placement_angles_deg),"search_step_mm":5,"maximum_candidates_per_stock":500,"stocks":[{"stock_id":i+1,"pose":asdict(pose)} for i,pose in enumerate(self.anchor)],"packing":packing,"route_metrics":route_metrics,"epoch":self.epoch,"observation_revision":self.last.revision,"items":items,"radius":radius,"margin":margin,"safe_z":safe,
                  "settings":settings,"profile":digest(p.to_dict()),"height":height,"safe_margin":safe_margin,"source":source,
                  "zones":getattr(self.last.obstacle_mask,"zones",[]),
                  "source_identity":self.identity(self.last),"safety_key":self.safety_key(self.last),
                  "geometry_sha256":self.safety_key(self.last)[0],
                  "fixtures_sha256":hashlib.sha256(self.last.obstacle_mask.tobytes()).hexdigest(),"program":program}
        token=digest(manifest)
        self.prepared={"manifest":manifest,"revision":token,"program":program,"sha256":hashlib.sha256(program.encode()).hexdigest(),
                       "points":points,"kinds":kinds,"owners":owners}
        return self.prepared
    def validate(self,frozen,p,require_fresh=True):
        if self.count<4 or self.prepared is None or frozen["revision"]!=self.prepared["revision"]:raise ValueError("Партия отозвана")
        m=frozen["manifest"]
        if m["schema"]!=3 or validate_target(m["target"])!=self.target:raise ValueError("Платформа CNC изменена")
        export_dialect(self.target)
        if digest(m)!=frozen["revision"] or frozen["program"]!=m["program"] or hashlib.sha256(frozen["program"].encode()).hexdigest()!=frozen["sha256"]:raise ValueError("Нарушена целостность предложения")
        if m["epoch"]!=self.epoch or m["observation_revision"]!=self.last.revision:raise ValueError("Ревизия наблюдения изменилась")
        if m["source_identity"]!=self.identity(self.last) or m["safety_key"]!=self.safety_key(self.last):raise ValueError("Источник или safety channels изменились")
        if m["profile"]!=digest(p.to_dict()):raise ValueError("Профиль изменён")
        if len(m["stocks"])!=len(self.last.candidates) or len({x["instance_id"] for x in m["items"]})!=len(m["items"]):raise ValueError("Состав/IDs изменились")
        if m["fixtures_sha256"]!=hashlib.sha256(self.last.obstacle_mask.tobytes()).hexdigest():raise ValueError("Крепления изменились")
        if require_fresh and not self.fresh():raise ValueError("Старое наблюдение")
        from .exclusion_zones import geometry_digest
        if m["geometry_sha256"]!=geometry_digest(self.last.obstacle_mask):raise ValueError("Зоны исключения изменились")
        for item in frozen["manifest"]["items"]:
            pose=self.last.candidates[item["stock_id"]-1]
            from .vision import Pose
            placement.check_fixed(parse(item["path"]),Pose(**item["pose"]),pose,p,self.last.obstacle_mask,
                                  frozen["manifest"]["radius"],frozen["manifest"]["margin"])
        from .nesting import verify_filled
        verify_filled(m["items"],self.last.candidates,p,self.last.obstacle_mask,m["radius"],m["margin"],m["packing"]["settings"]["gap_mm"])
        return True
