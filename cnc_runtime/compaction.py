"""Bounded rigid compaction of a validated packing, with the same safety checks.

Native bin packing minimizes occupied stock, not the envelope within each stock.
This second pass groups products without changing stock assignment or angle.
The untouched candidate remains available to the material/time selector.
"""
import copy
import math
import numpy as np
from . import nesting, placement
from .toolpath import parse


def bounds(item):
    points=np.asarray(parse(item['path']).points)[:,:2]
    return np.array([points.min(0),points.max(0)])


def envelope(items):
    boxes=np.asarray([bounds(item) for item in items])
    return np.array([boxes[:,0].min(0),boxes[:,1].max(0)])


def area(items):
    return sum(float(np.prod(np.diff(envelope([i for i in items if i['stock_id']==stock]),axis=0)))
               for stock in {i['stock_id'] for i in items})


def compact(items,poses,profile,obstacle,radius,margin,gap,cancel,*,budget=1800):
    rows=copy.deepcopy(items);before=area(rows);tested=0;moved=set()
    blocked=nesting.blockers(profile,obstacle)
    manual=profile.nesting.get('manual',{});raster_cache={};cache_bytes=0

    def interrupted():
        if cancel.is_set():raise ValueError('Подготовка отменена')

    def raster(item):
        nonlocal cache_bytes
        key=(item['instance_id'],item['path'])
        if key in raster_cache:return raster_cache[key]
        pose=poses[item['stock_id']-1];path=parse(item['path'])
        clear=placement.clearance(profile,pose,path,radius,margin+placement.stability_reserve(pose))
        value=nesting.footprint_roi(path,pose,profile,obstacle.shape,nesting.pair_padding(radius,gap),convex=item['type_id']=='source')
        # Cache cropped masks only, at most 32 MiB, without retaining old edits.
        for old in list(raster_cache):
            if old[0]==item['instance_id']:cache_bytes-=raster_cache.pop(old)[2].nbytes
        if cache_bytes+value[2].nbytes>32*1024*1024:raster_cache.clear();cache_bytes=0
        if value[2].nbytes<=32*1024*1024:raster_cache[key]=value;cache_bytes+=value[2].nbytes
        return value

    def occupy(target,item):
        x,y,crop=raster(item)
        target[y:y+crop.shape[0],x:x+crop.shape[1]]|=crop

    def shifted(item,local):
        row={**item,'placement':{'local':list(map(float,local)),'reason':'Уплотнение группы изделий'}}
        row['path']=placement.placed(parse(item['source']),local).source
        return row

    stocks=sorted({i['stock_id'] for i in rows})
    for stock_index,stock in enumerate(stocks):
        interrupted()
        # Reserve a fair share for later stocks; a hard first stock must not
        # consume the entire bounded search before they are considered.
        stock_limit=tested+(budget-tested)//(len(stocks)-stock_index)
        indices=[j for j,i in enumerate(rows) if i['stock_id']==stock]
        pose=poses[stock-1];theta=math.radians(pose.angle)
        axes=np.array([[math.cos(theta),-math.sin(theta)],[math.sin(theta),math.cos(theta)]])
        corners=(np.asarray(pose.corners)-[pose.x,pose.y])@axes
        blank=np.array([corners.min(0),corners.max(0)])
        origin=np.asarray(profile.work_zero_mm)
        preferred=min(((x,y) for x in (0,1) for y in (0,1)),
                      key=lambda ij:np.linalg.norm(np.where(ij,blank[1],blank[0])@axes.T+[pose.x,pose.y]-origin))

        def score(box):
            size=box[1]-box[0]
            slack=np.where(preferred,blank[1]-box[1],box[0]-blank[0]).sum()
            return tuple(round(float(v),5) for v in (np.prod(size),size.sum(),slack))

        # Coarsen only for large stocks, keeping both candidate allocation and
        # geometry checks bounded. Existing placements always remain candidates.
        step=max(2.,math.sqrt(pose.length*pose.width/10000))
        for _ in range(2):
            changed=False
            for index in sorted(indices,key=lambda j:(-rows[j].get('area_estimate_mm2',0),rows[j]['instance_id'])):
                interrupted()
                item=rows[index]
                if item['instance_id'] in manual or tested>=stock_limit:continue
                other=[rows[j] for j in indices if j!=index]
                rest=envelope(other) if other else None
                baseline=score(envelope([rows[j] for j in indices]))
                angle=item['placement']['local'][2];source=parse(item['source'])
                rotated=np.asarray(placement.placed(source,(0,0,angle)).points)[:,:2]
                base=np.array([rotated.min(0),rotated.max(0)])

                def rank(local):
                    box=base+np.asarray(local[:2])
                    if rest is not None:box=np.array([np.minimum(box[0],rest[0]),np.maximum(box[1],rest[1])])
                    return score(box)

                occupied=np.zeros(obstacle.shape,np.uint8)
                for j,row in enumerate(rows):
                    if j!=index:occupy(occupied,row)

                def accept(path):
                    points=np.asarray(path.points)[:,:2]
                    box=np.array([points.min(0),points.max(0)])
                    if rest is not None:box=np.array([np.minimum(box[0],rest[0]),np.maximum(box[1],rest[1])])
                    if score(box)>=baseline:return False
                    clear=placement.clearance(profile,pose,path,radius,margin+placement.stability_reserve(pose))
                    rois=nesting.filled_rois(path,pose,profile,obstacle.shape,radius,margin,gap,item['type_id']=='source')
                    return nesting.fits_rois(rois,blocked,occupied)

                found=placement.search(source,pose,profile,obstacle,radius,margin+placement.stability_reserve(pose),
                    step,[angle],cancel,limit=min(400,stock_limit-tested),accept=accept,candidate_rank=rank,rank_ceiling=baseline)
                tested+=found['tested'];interrupted()
                if found['status']=='found':
                    rows[index]=shifted(item,found['local']);moved.add(item['instance_id']);changed=True
            if not changed:break

        # Move the compact group as a whole toward one shared stock corner.
        # An accepted manual placement anchors the group and is never moved.
        if any(rows[j]['instance_id'] in manual for j in indices) or tested>=stock_limit:continue
        group=[rows[j] for j in indices];box=envelope(group);baseline=score(box)
        lo=blank[0]-box[0];hi=blank[1]-box[1]
        offsets=[(float(x),float(y)) for x in np.arange(lo[0],hi[0]+step/2,step)
                 for y in np.arange(lo[1],hi[1]+step/2,step)]
        offsets.sort(key=lambda xy:score(box+xy))
        sources=[parse(row['source']) for row in group]
        outside=np.zeros(obstacle.shape,np.uint8)
        for j,row in enumerate(rows):
            if j not in indices:occupy(outside,row)
        for dx,dy in offsets[:min(400,stock_limit-tested)]:
            interrupted()
            if score(box+[dx,dy])>=baseline:break
            tested+=1
            locals_=[[row['placement']['local'][0]+dx,row['placement']['local'][1]+dy,
                      row['placement']['local'][2]] for row in group]
            try:
                occupied=outside.copy()
                for row,source,local in zip(group,sources,locals_):
                    path=placement.placed(source,local)
                    clear=placement.clearance(profile,pose,path,radius,margin+placement.stability_reserve(pose))
                    rois=nesting.filled_rois(path,pose,profile,obstacle.shape,radius,margin,gap,row['type_id']=='source')
                    if not nesting.fits_rois(rois,blocked,occupied):raise ValueError('Collision')
                    x,y,crop=rois[1];occupied[y:y+crop.shape[0],x:x+crop.shape[1]]|=crop
                    placement.check_fixed(path,pose,pose,profile,obstacle,radius,margin)
                    placement.require_accuracy(profile,pose,path)
                proposal=[shifted(row,local) for row,local in zip(group,locals_)]
                candidate=rows.copy()
                for j,row in zip(indices,proposal):candidate[j]=row
                nesting.verify_filled(candidate,poses,profile,obstacle,radius,margin,gap)
            except ValueError:continue
            rows=candidate;moved.update(i['instance_id'] for i in proposal);break
    interrupted()
    nesting.verify_filled(rows,poses,profile,obstacle,radius,margin,gap)
    after=area(rows)
    if after>before+1e-4:raise ValueError('Compaction increased the occupied envelope')
    return rows,dict(method='bounded_rigid_compaction',before_mm2=before,after_mm2=after,
                     tested=tested,budget=budget,moved=sorted(moved),global_optimum=False)
