"""Directed whole-CAM routing. Estimates only; never controller configuration."""
import math
import numpy as np
from .toolpath import parse

DEFAULT = dict(strategy="improved", velocity=[100.,100.,30.], acceleration=[300.,300.,100.], start=[0.,0.,30.], end=[0.,0.,30.])

def settings(value):
    s={**DEFAULT,**value}
    if set(s)!=set(DEFAULT) or s['strategy'] not in ('original','nearest','improved','rows_x','rows_y'):raise ValueError('Route settings')
    for k in ('velocity','acceleration','start','end'):
        if len(s[k])!=3 or not all(math.isfinite(x) for x in s[k]):raise ValueError('Finite XYZ required')
    if min(s['velocity']+s['acceleration'])<=0:raise ValueError('Positive mm/s and mm/s² required')
    return s

def seconds(a,b,s):
    times=[]
    for d,v,acc in zip(np.abs(np.asarray(b)-a),s['velocity'],s['acceleration']):
        times.append(2*math.sqrt(d/acc) if d<=v*v/acc else d/v+v/acc)
    return max(times)

def endpoints(item,poses,z):
    p=np.asarray(parse(item['path']).transformed(poses[item['stock_id']-1]));p[:,2]+=z
    return p[0],p[-1]

def metrics(items,poses,s,safe,z,cache=None,cost_only=False):
    current=np.asarray(s['start']);length=elapsed=0.
    for item in items:
        first,last=cache[item['instance_id']] if cache is not None else endpoints(item,poses,z)
        for target in ([current[0],current[1],safe],[first[0],first[1],safe],first):
            length+=float(np.linalg.norm(np.asarray(target)-current));elapsed+=seconds(current,target,s);current=np.asarray(target)
        current=last
    for target in ([current[0],current[1],safe],s['end']):
        length+=float(np.linalg.norm(np.asarray(target)-current));elapsed+=seconds(current,target,s);current=np.asarray(target)
    if cost_only:return {"rapid_estimate_s":elapsed}
    boxes=[]
    for stock in sorted({i['stock_id'] for i in items}):
        # Material compactness is measured in stock coordinates.
        pts=np.concatenate([np.asarray(parse(i['path']).points)[:,:2] for i in items if i['stock_id']==stock])
        boxes.append(float(np.prod(np.ptp(pts,axis=0))))
    return dict(rapid_length_mm=length,rapid_estimate_s=elapsed,used_stocks=len(boxes),envelope_area_mm2=sum(boxes),placed=len(items),estimate_note='Rest-to-rest synchronized axes; specified estimate start/end, not measured machine pose; cutting time excluded')

def plan(items,poses,value,safe,z,cancel):
    s=settings(value);result=list(items)
    cache={i['instance_id']:endpoints(i,poses,z) for i in items}
    # Each bounded candidate uses cached parsed directed endpoints.
    cost=lambda rows:metrics(rows,poses,s,safe,z,cache,True)['rapid_estimate_s']
    if s['strategy'] in ('nearest','improved'):
        pending=list(items);result=[]
        while pending:
            if cancel.is_set():raise ValueError('Route cancelled')
            current=cache[result[-1]['instance_id']][1] if result else s['start']
            def transfer(item):
                first=cache[item['instance_id']][0]
                up=[current[0],current[1],safe];above=[first[0],first[1],safe]
                return seconds(current,up,s)+seconds(up,above,s)+seconds(above,first,s)
            chosen=min(pending,key=transfer);result.append(chosen);pending.remove(chosen)
    elif s['strategy'].startswith('rows_'):
        axis=0 if s['strategy']=='rows_x' else 1
        result.sort(key=lambda i:(round(endpoints(i,poses,z)[0][1-axis]/10),endpoints(i,poses,z)[0][axis],i['instance_id']))
    baseline=cost(result)
    if s['strategy']=='improved':
        # Directed cost is fully recomputed, including estimate endpoints.
        attempts=0
        for _ in range(2):
            changed=False
            for a in range(len(result)):
                for b in range(a+1,len(result)):
                    if cancel.is_set():raise ValueError('Route cancelled')
                    attempts+=1
                    if attempts>1000:break
                    candidate=result[:a]+list(reversed(result[a:b+1]))+result[b+1:]
                    c=cost(candidate)
                    if c+1e-9<baseline:result=candidate;baseline=c;changed=True
            if not changed:break
    return result,metrics(result,poses,s,safe,z)
