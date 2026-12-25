"""Several configured processors, one frozen frame and one canonical VisionMap."""
import json
import threading
from concurrent.futures import ThreadPoolExecutor,wait
from pathlib import Path
import numpy as np
from .vision_processor import Processor
from .vision_map import adapt,geometry_mask,AREA_KINDS,ROLES
from .screph_bridge import frame_hash,NoNewFrame


def grouped(entries):
    if not isinstance(entries,list) or not 1<=len(entries)<=8:raise ValueError("Configure 1…8 processors")
    groups={}
    for entry in entries:
        key=json.dumps([str(Path(entry['package']).resolve()),entry['digest'],entry['python'],entry.get('parameters',{})],sort_keys=True,allow_nan=False)
        if not entry.get('approved'):raise ValueError("Selected processor bytes require approval")
        if key not in groups:groups[key]={**entry,'bindings':dict(entry['bindings'])}
        else:
            bindings=groups[key]['bindings']
            for port,binding in entry['bindings'].items():
                if port in bindings and bindings[port]!=binding:raise ValueError("One output cannot have conflicting role bindings")
                bindings[port]=binding
    if len(groups)>4:raise ValueError("At most four distinct processor processes")
    return list(groups.values())


def merge(parts,frame,identity):
    """Normalize each publisher's explicit ROI once, then adapt all roles together."""
    if identity['shape']!=list(frame.shape) or identity['frame_digest']!=frame_hash(frame):raise ValueError("Input identity changed")
    outputs=[];ports={};bindings={};origins={}
    for prefix,manifest,bundle,mapping in parts:
        if bundle.get('schema_version')!='1.0.0' or bundle.get('source',{}).get('shape')!=list(frame.shape):raise ValueError("Processor returned a different frame shape")
        declared={p['key'] for p in manifest['outputs']}
        if set(bundle['ports'])-declared:raise ValueError("Undeclared processor output")
        for output in manifest['outputs']:
            old=output['key'];key=prefix+':'+old;port=bundle['ports'].get(old)
            definition={**output,'key':key};binding=mapping.get(old)
            if binding:bindings[key]=binding
            origins[key]={'processor':prefix,'port':old,'kind':output['kind']}
            if port is not None:
                port=dict(port)
                if port['kind']!=output['kind'] or port.get('coordinate_space')!=output.get('coordinate_space'):raise ValueError("Published output type/coordinate mismatch: "+key)
                if binding and port['kind'] in AREA_KINDS:
                    mask=geometry_mask(bundle,old,list(frame.shape[1::-1]),binding)
                    kind='mask'
                    if port['kind']=='instance_mask':
                        # Preserve original instance labels after validated ROI conversion.
                        full=np.zeros(frame.shape[:2],np.int32)
                        x,y=port['roi_offset'];value=port['value'];h,w=value.shape
                        full[y:y+h,x:x+w]=value;mask=full;kind='instance_mask'
                    port={**port,'value':mask,'kind':kind,'coordinate_space':'source_image_px','units':'px','roi_offset':[0,0]}
                    definition={**definition,'kind':kind,'coordinate_space':'source_image_px','units':'px'}
                ports[key]=port
            outputs.append(definition)
    bundle={'schema_version':'1.0.0','source':{'shape':list(frame.shape),'roi':[0,0,*frame.shape[1::-1]]},'ports':ports}
    result=adapt(bundle,outputs,bindings,identity,frame)
    result.document['publishers']=origins
    return result


class ProcessorPipeline:
    def __init__(self,entries):
        self.processors=[];self.last_document=None;self.last_failure=None
        self.pool=None;self.closed=False;self.lock=threading.Lock()
        try:
            for entry in grouped(entries):
                processor=Processor(entry['package'],entry['digest'],entry['bindings'],entry['python'],True,required=(),parameters=entry.get('parameters',{}))
                self.processors.append(processor)
            self.pool=ThreadPoolExecutor(max_workers=len(self.processors),thread_name_prefix='cnc-vision')
        except Exception:
            self.close();raise

    def process_frame(self,frame,identity,*,inspection=False):
        if not self.lock.acquire(blocking=False):raise ValueError('Processor pipeline busy')
        parts=[]
        try:
            self.last_inspection=None
            if self.closed:raise ValueError(self.last_failure or 'Processor pipeline closed')
            # Each approved processor owns its child process and private IPC
            # files. Fan out only this frozen frame (at most four workers).
            # Reuse the bounded executor: per-frame thread teardown delays the
            # capture loop on Windows. close() drains calls before closing IPC.
            pending=[self.pool.submit(p.process_frame,frame,identity,raw=True,**({'inspection':True} if inspection else {})) for p in self.processors]
            wait(pending)
            errors=[f.exception() for f in pending if f.exception() is not None]
            # A stale frame is transient, but must not conceal a code/IPC error
            # from a sibling processing the same input. All calls are drained.
            terminal=next((e for e in errors if not isinstance(e,NoNewFrame)),None)
            if terminal:raise terminal
            if errors:raise errors[0]
            bundles=[future.result() for future in pending]
            self.last_inspection=[p.last_inspection for p in self.processors] if inspection else None
            for index,(processor,bundle) in enumerate(zip(self.processors,bundles)):
                parts.append((f'p{index}',processor.manifest,bundle,processor.bindings))
            result=merge(parts,frame,identity)
            result.document['processors']=[{'digest':p.digest,'pid':p.pid,'latency_s':p.latency} for p in self.processors]
            self.last_document=result.document
            if not result.document['ready']:raise ValueError("Processing outputs are incomplete: "+str(result.document['errors'])+str(result.document['missing_roles']))
            return result
        except NoNewFrame:raise
        except Exception as error:
            if self.last_failure is None:self.last_failure=str(error)
            self.close();raise
        finally:self.lock.release()

    def close(self):
        if self.closed:return
        self.closed=True
        if self.pool is not None:self.pool.shutdown(wait=True,cancel_futures=True)
        errors=[]
        for processor in self.processors:
            try:processor.close()
            except Exception as error:errors.append(error)
        if errors:raise RuntimeError('Processor drain failed: '+str(errors[0])) from errors[0]
