"""A fixed conservative envelope prevents one-pixel camera noise from restarting CAM.

Accepted pixels never enlarge the machining area. A later frame must stay inside
the ORIGINAL uncertainty envelope in both directions, so drift cannot accumulate.
The current capture timestamp remains untouched and is still the Apply deadline.
"""
import copy
import math
import cv2
import numpy as np
from .exclusion_zones import SafetyMask


class Envelope:
    def __init__(self,observation):
        self.poses=copy.deepcopy(observation.candidates)
        obstacle=observation.obstacle_mask
        self.raw=copy.deepcopy(obstacle)
        self.channels=[np.asarray(getattr(obstacle,k,obstacle)).copy() for k in ('fixture','material','outside')]
        self.kernel=np.ones((3,3),np.uint8)
        self.expanded=[cv2.dilate(mask,self.kernel) for mask in self.channels]
        self.safety=SafetyMask(*self.expanded,copy.deepcopy(getattr(obstacle,'zones',[])))

    def accepts(self,observation):
        if len(self.poses)!=len(observation.candidates):return False
        for a,b in zip(self.poses,observation.candidates):
            if (a.source_id!=b.source_id or math.hypot(a.x-b.x,a.y-b.y)>.4
                    or max(abs(a.length-b.length),abs(a.width-b.width))>.4
                    or abs((a.angle-b.angle+90)%180-90)>.4):return False
        obstacle=observation.obstacle_mask
        current=[np.asarray(getattr(obstacle,k,obstacle)) for k in ('fixture','material','outside')]
        if not np.array_equal(np.maximum.reduce(current),np.asarray(obstacle)):return False
        for original,expanded,now in zip(self.channels,self.expanded,current):
            if now.shape!=original.shape or np.any((now>0)&(expanded==0)):return False
            if np.any((original>0)&(cv2.dilate(now,self.kernel)==0)):return False
        return True

    def install(self,observation):
        observation.measured_candidates=copy.deepcopy(observation.candidates)
        observation.candidates=copy.deepcopy(self.poses)
        observation.obstacle_mask=copy.deepcopy(self.safety)
        observation.stability_envelope={'boundary_px':1,'translation_mm':.4,'rotation_deg':.4,'size_mm':.4}
