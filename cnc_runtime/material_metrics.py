"""Material metrics from accepted geometry, independent of native certificates."""
import math
import cv2
import numpy as np
from . import nesting, placement
from .toolpath import parse


def largest_rectangle(mask):
    """Largest all-true axis-aligned rectangle; O(rows*columns) histogram stack."""
    heights=np.zeros(mask.shape[1],dtype=int);best=0
    for row in mask:
        heights=np.where(row,heights+1,0)
        stack=[]
        for right in range(len(heights)+1):
            height=int(heights[right]) if right<len(heights) else 0
            left=right
            while stack and stack[-1][1]>height:
                left,h=stack.pop();best=max(best,h*(right-left))
            if not stack or stack[-1][1]<height:stack.append((left,height))
    return best


def measure(items,poses,profile,obstacle,radius,margin,gap):
    used={item['stock_id'] for item in items}
    stock_area=sum(poses[i-1].length*poses[i-1].width for i in used)
    product_area=sum(item['area_estimate_mm2'] for item in items)
    occupied=nesting.blockers(profile,obstacle)
    for item in items:
        pose=poses[item['stock_id']-1];path=parse(item['path'])
        clear=placement.clearance(profile,pose,path,radius,margin+placement.stability_reserve(pose))
        occupied=np.maximum(occupied,nesting.footprint(path,pose,profile,obstacle.shape,nesting.pair_padding(radius,gap),convex=item['type_id']=='source'))
    remainders=[]
    for stock in sorted(used):
        pose=poses[stock-1]
        # Bounded physical sampling. This remainder is an estimate, not a
        # geometric guarantee about a subsequent job.
        step=max(.5,pose.length/240,pose.width/240)
        xs=np.arange(-pose.length/2+step/2,pose.length/2,step)
        ys=np.arange(-pose.width/2+step/2,pose.width/2,step)
        x,y=np.meshgrid(xs,ys);local=np.column_stack([x.ravel(),y.ravel()])
        a=math.radians(pose.angle);axes=np.array([[math.cos(a),-math.sin(a)],[math.sin(a),math.cos(a)]])
        world=local@axes.T+[pose.x,pose.y]
        pixels=profile.calibration.transform(world,True).astype(np.float32)
        mapped=cv2.remap(occupied,pixels[:,0].reshape(x.shape),pixels[:,1].reshape(x.shape),cv2.INTER_NEAREST,borderMode=cv2.BORDER_CONSTANT,borderValue=255)
        free=mapped==0
        if free.size:free=cv2.erode(free.astype(np.uint8),np.ones((3,3),np.uint8),borderType=cv2.BORDER_CONSTANT,borderValue=0)>0
        remainders.append(dict(stock_id=stock,area_estimate_mm2=largest_rectangle(free)*step*step,sample_mm=step))
    return dict(stock_area_mm2=stock_area,loaded_stock_area_mm2=sum(p.length*p.width for p in poses),
                product_area_estimate_mm2=product_area,utilization_estimate=product_area/stock_area if stock_area else 0,
                used_stocks=len(used),useful_remainder_mm2=sum(r['area_estimate_mm2'] for r in remainders),
                remainders=remainders,area_note='Filled product area / used stock area; remaining rectangle is a sampled estimate')
