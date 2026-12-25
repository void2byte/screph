"""One unchanged CAM trajectory per observed stock, without nesting products."""
import hashlib
import time
import cv2
import numpy as np
from . import nesting,placement
from .toolpath import parse


def place_each(poses,profile,obstacle,radius,margin,source,cancel):
    start=time.monotonic();settings=nesting.settings(profile.nesting)
    path=parse(source);digest=hashlib.sha256(source.encode()).hexdigest()
    area=abs(cv2.contourArea(np.ascontiguousarray(np.asarray(path.points,np.float32)[:,:2])))
    blocked=nesting.blockers(profile,obstacle);occupied=np.zeros(obstacle.shape,np.uint8)
    items=[];missing=[];tested=0
    for index,pose in enumerate(poses,1):
        if cancel.is_set():raise ValueError('Подготовка отменена')
        key=f'source-{index}';reserve=placement.stability_reserve(pose)
        def accept(candidate):
            rois=nesting.filled_rois(candidate,pose,profile,obstacle.shape,radius,margin,0,True)
            return nesting.fits_rois(rois,blocked,occupied)
        edit=settings.get('manual',{}).get(key)
        if edit:
            if edit['stock_key']!=nesting.stock_key(pose) or edit['source_sha256']!=digest:
                raise ValueError('Manual stock/source correspondence lost: '+key)
            local=placement.placed(path,edit['local'])
            placement.check_fixed(local,pose,pose,profile,obstacle,radius,margin)
            placement.require_accuracy(profile,pose,local)
            if not accept(local):raise ValueError('Manual draft intersects fixture/exclusion: '+key)
            found=dict(status='found',local=edit['local'],tested=0)
        else:
            # Reserve search for other permitted angles if the zero-degree
            # search is exhausted or reaches its finite budget.
            found=dict(status='no_fit',reason='Search budget exhausted',tested=0)
            remaining=settings['budget']-tested
            angles=sorted(profile.placement_angles_deg,key=lambda a:(abs(a)>1e-9,abs(a),a))
            for number,angle in enumerate(angles):
                allowance=min(500,max(0,remaining//(len(angles)-number)))
                found=placement.search(path,pose,profile,obstacle,radius,margin+reserve,2,
                    [angle],cancel,limit=allowance,accept=accept)
                tested+=found['tested'];remaining-=found['tested']
                if found['status'] in ('found','cancelled'):break
            if found['status']=='cancelled':raise ValueError('Подготовка отменена')
            if found['status']!='found':
                missing.append(dict(type_id='source',instance_id=key,stock_id=index,reason=found['reason']))
                continue
            local=placement.placed(path,found['local'])
        x,y,crop=nesting.footprint_roi(local,pose,profile,obstacle.shape,radius,convex=True)
        occupied[y:y+crop.shape[0],x:x+crop.shape[1]]|=crop
        items.append(dict(instance_id=key,stock_id=index,type_id='source',source=source,
            source_sha256=digest,placement=found,path=local.source,area_estimate_mm2=area))
    return items,dict(settings=settings,mode='per_stock',status='partial' if missing else 'complete',
        catalog={'source':dict(source=source,source_sha256=digest,bounds_mm=path.bounds())},
        requested={'source':len(poses)},placed={'source':len(items)},unplaced=missing,tested=tested,
        elapsed_s=time.monotonic()-start,raster_allowance_mm=.30,global_optimum=False)
