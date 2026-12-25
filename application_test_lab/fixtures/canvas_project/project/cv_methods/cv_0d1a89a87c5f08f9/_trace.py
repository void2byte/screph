"""Optional bounded inspection of actual operations; copied into source delivery."""
import copy
import json
import numpy as np


class Trace:
    def __init__(self, enabled=False):
        self.enabled=enabled;self.steps=[];self.used=0;self.arrays=0;self.warnings=[]

    def capture(self, node, method, parameters, result, source, inputs=()):
        if not self.enabled:return
        if len(self.steps)>=64:
            if not self.warnings:self.warnings.append('Inspection limited to 64 steps')
            return
        ports={}
        def freeze(value,depth=0):
            if depth>12:raise ValueError('Inspection depth limit')
            if isinstance(value,np.ndarray):
                if value.dtype.hasobject or self.used+value.nbytes>12*1024*1024 or self.arrays>=96:raise ValueError('Inspection byte/array limit')
                self.used+=value.nbytes;self.arrays+=1
                return value.copy()
            if isinstance(value,dict):
                if len(value)>1024:raise ValueError('Inspection record limit')
                return {k:freeze(v,depth+1) for k,v in value.items()}
            if isinstance(value,(tuple,list)):
                if len(value)>4096:raise ValueError('Inspection list limit')
                return [freeze(v,depth+1) for v in value]
            if isinstance(value,np.generic):value=value.item()
            raw=json.dumps(value,allow_nan=False)
            if len(raw)>16384:raise ValueError('Inspection value limit')
            return value
        kinds={'image':'image','mask':'mask','contours':'contours','elements':'elements',
               'detections':'detections','points':'points','keypoints':'keypoints','metrics':'values','values':'values','text':'text'}
        for key,kind in kinds.items():
            if key not in result:continue
            value=result[key]
            port={'kind':kind,'state':'absent' if value is None else 'present',
                  'coordinate_space':'base_roi','units':'px','roi_offset':source['roi'][:2]}
            try:port['value']=freeze(value)
            except (ValueError,TypeError) as error:port.update(state='error',value=None,reason=str(error))
            ports[key]=port
        self.steps.append({'id':str(node),'method':str(method),'parameters':copy.deepcopy(parameters),
                           'inputs':list(inputs),'source':dict(source),'ports':ports})

    def finish(self,bundle):
        if self.enabled:bundle['trace']={'schema':'cv.processing-trace.v1','steps':self.steps,'warnings':self.warnings}
        return bundle
