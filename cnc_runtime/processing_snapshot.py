"""Bounded, display-only projection of typed outputs from one executed frame.

Never runs code or supplies machining geometry. PNG payloads cross private
Capture IPC; explicit coordinates and original values remain visible metadata.
"""
import json
import hashlib
import cv2
import numpy as np
from .vision_map import diagnostic


def _preview(port,source):
    kind=port['kind'];value=port.get('value')
    shape=source['shape'][:2]
    # A transformed image is still viewable in its own pixel coordinates.
    # 'current' does not declare a mapping back onto the camera frame.
    if kind=='image' and port.get('coordinate_space')=='current':
        if not isinstance(value,np.ndarray) or value.dtype!=np.uint8 or value.ndim not in (2,3):raise ValueError('Image preview requires uint8 pixels')
        if value.ndim==3 and value.shape[2] not in (3,4):raise ValueError('Image channel count')
        h,w=value.shape[:2]
        if not 0<w*h<=8_000_000:raise ValueError('Image pixel budget')
        return value,[0,0,w,h],False
    roi=[0,0,shape[1],shape[0]] if port.get('coordinate_space')=='source_image_px' else source['roi']
    if port.get('coordinate_space') not in ('source_image_px','base_roi') or port.get('units','px')!='px':
        raise ValueError('No declared pixel mapping for this visual output')
    x,y,w,h=roi
    if min(x,y)<0 or min(w,h)<=0 or x+w>shape[1] or y+h>shape[0] or w*h>8_000_000:raise ValueError('Inspection ROI bounds')
    if port.get('roi_offset')!=[x,y]:raise ValueError('Inspection ROI offset mismatch')
    if kind in ('mask','image','instance_mask'):
        if not isinstance(value,np.ndarray) or value.shape[:2]!=(h,w):raise ValueError('Visual shape differs from ROI')
        if kind=='instance_mask':
            if value.ndim!=2 or value.dtype.kind not in 'iu' or np.any(value<0):raise ValueError('Instance labels must be nonnegative integers')
            a=value.astype(np.uint32)
            pixels=np.stack([(a*73)%255,(a*139)%255,(a*211)%255],axis=-1).astype(np.uint8)
        else:
            if value.dtype!=np.uint8 or value.ndim not in (2,3) or value.ndim==3 and value.shape[2] not in (3,4):raise ValueError('Preview supports uint8 gray/BGR/BGRA images')
            if kind=='mask' and value.ndim!=2:raise ValueError('Mask must have one channel')
            pixels=value
        return pixels,roi,kind!='image'
    pixels=np.zeros((h,w,3),np.uint8)
    def points(data):
        a=np.asarray(data,float)
        if a.size>100000 or a.ndim not in (2,3) or a.shape[-1]!=2 or not np.isfinite(a).all():raise ValueError('Invalid/oversized points')
        if np.any(a<0) or np.any(a>=[w,h]):raise ValueError('Visual geometry outside ROI')
        return np.rint(a).astype(np.int32).reshape(-1,2)
    if kind=='contours':
        if not isinstance(value,(tuple,list)) or len(value)>1024:raise ValueError('Contour count/type')
        for contour in value:cv2.polylines(pixels,[points(contour)],False,(0,220,255),2)
    elif kind in ('points','keypoints'):
        for xx,yy in points(value):cv2.circle(pixels,(int(xx),int(yy)),3,(0,220,255),-1)
    elif kind in ('elements','detections'):
        if not isinstance(value,(tuple,list)) or len(value)>1024:raise ValueError('Geometry count/type')
        for record in value:
            fmt=record.get('geometry_format');data=record.get('data')
            if kind=='detections':fmt='rect_'+record.get('bbox_format','');data=record.get('bbox')
            if fmt=='polygon':q=points(data)
            elif fmt in ('rect_xywh','rect_xyxy'):
                xx,yy,ww,hh=data
                if fmt=='rect_xyxy':ww-=xx;hh-=yy
                q=points([[xx,yy],[xx+ww,yy],[xx+ww,yy+hh],[xx,yy+hh]])
            elif fmt=='rotated_rect':
                center,axes,angle=data;q=points(cv2.boxPoints((tuple(center),tuple(axes),float(angle))))
            else:raise ValueError('No preview for explicit geometry format: '+str(fmt))
            cv2.polylines(pixels,[q],True,(0,220,255),2)
    else:raise ValueError('No preview renderer for kind='+str(kind))
    return pixels,roi,True


def processor_snapshot(manifest,bundle,bindings,digest,parameters):
    """At most 1 MiB of PNGs per publisher, <=4 publishers. No live state reads."""
    entries=[];used=0;warnings=[];images={}
    def add(key,port,source,step=None):
        nonlocal used
        if len(entries)>=128:
            if not warnings:warnings.append('Inspection limited to 128 outputs')
            return
        row={'key':key,'kind':port.get('kind'),'state':port.get('state'),'role':bindings.get(key,{}).get('role'),
             'coordinate_space':port.get('coordinate_space'),'roi_offset':port.get('roi_offset'),
             'units':port.get('units'),'step':step,'reason':port.get('reason','')}
        value=port.get('value')
        if isinstance(value,np.ndarray):row.update(shape=list(value.shape),dtype=str(value.dtype))
        try:
            if row['state'] not in ('present','empty'):raise ValueError(row['reason'] or 'Output is '+str(row['state']))
            if row['kind'] in ('values','scalar','text'):
                row['value']=diagnostic(value)
                if len(json.dumps(row,ensure_ascii=False,allow_nan=False).encode())>16384:raise ValueError('Inspection value budget')
            else:
                pixels,roi,overlay=_preview(port,source)
                ok,png=cv2.imencode('.png',pixels,[cv2.IMWRITE_PNG_COMPRESSION,1])
                if not ok:raise ValueError('PNG encoding failed')
                digest=hashlib.sha256(png).digest()
                if digest not in images:
                    if used+len(png)>1024*1024:raise ValueError('Preview byte budget exceeded; select fewer outputs')
                    used+=len(png);images[digest]=png.tobytes()
                row.update(png=images[digest],roi=roi,overlay=overlay)
        except (ValueError,TypeError,KeyError,cv2.error) as error:row['reason']=str(error)
        entries.append(row)
    trace=bundle.get('trace',{})
    if trace.get('schema')=='cv.processing-trace.v1' and isinstance(trace.get('steps'),list):
        for step in trace['steps'][:64]:
            info={k:step.get(k) for k in ('id','method','parameters','inputs')}
            for key,port in step.get('ports',{}).items():add(key,port,step['source'],info)
        warnings.extend(trace.get('warnings',[])[:16])
    else:warnings.append('This package returns final outputs only; it did not publish an operation trace.')
    for key,port in bundle.get('ports',{}).items():add(key,port,bundle['source'])
    return {'package':manifest.get('package_name',manifest.get('name','Python')),'digest':digest,
            'parameters':parameters,'entries':entries,'warnings':warnings}
