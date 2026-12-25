"""Bounded JSON + NPY data plane, no pickle and no serializer dispatch."""
import json
import io
from pathlib import Path
import numpy as np
from .screph_bridge import sha, inside, MAX_BYTES

def write(root,value):
    root=Path(root);arrays=[];total=0;chunks=[]
    def cost(v,depth=0):
        if depth>24:raise ValueError("Wire nesting")
        if isinstance(v,np.ndarray):return (1,v.nbytes)
        items=v.values() if isinstance(v,dict) else v if isinstance(v,(tuple,list)) else ()
        n=b=0
        for item in items:
            nn,bb=cost(item,depth+1);n+=nn;b+=bb
        return n,b
    if isinstance(value,dict) and isinstance(value.get("ports"),dict):
        value={**value,"ports":dict(value["ports"])}
        budget=0;bytes_used=0
        for key,port in value["ports"].items():
            n,b=cost(port)
            if n>96 or budget+n>250 or bytes_used+b>MAX_BYTES-1024*1024:
                value["ports"][key]={**port,"state":"error","value":None,"reason":"Port array/byte delivery budget exceeded; reduce output complexity"}
            else:budget+=n;bytes_used+=b
    def enc(v,depth=0):
        nonlocal total
        if depth>24:raise ValueError("Wire nesting")
        if isinstance(v,np.ndarray):
            if v.dtype.hasobject or v.nbytes>MAX_BYTES:raise ValueError("Wire dtype/size")
            if len(arrays)>=256:raise ValueError("Wire array count")
            name="a%d.npy"%len(arrays);arrays.append(name)
            buffer=io.BytesIO();np.save(buffer,v,allow_pickle=False)
            data=buffer.getvalue();offset=total;chunks.append(data);total+=len(data)
            if total>MAX_BYTES:raise ValueError("Wire total budget")
            return {"$array":"arrays.bin","offset":offset,"size":len(data),"sha256":sha(data)}
        if isinstance(v,np.generic):v=v.item()
        if isinstance(v,dict):
            if len(v)>4096 or "$array" in v:raise ValueError("Reserved wire key/count")
            return {str(k):enc(x,depth+1) for k,x in v.items()}
        if isinstance(v,(tuple,list)):
            if len(v)>100000:raise ValueError("Wire list budget")
            return [enc(x,depth+1) for x in v]
        if v is None or type(v) in (str,int,float,bool):return v
        raise ValueError("Unsupported wire type")
    data=json.dumps(enc(value),allow_nan=False).encode()
    if len(data)>1024*1024:raise ValueError("Wire JSON budget")
    (root/"arrays.bin").write_bytes(b"".join(chunks))
    (root/"result.json").write_bytes(data)

def read(root):
    root=Path(root)
    if sum(p.stat().st_size for p in root.iterdir() if p.is_file())>MAX_BYTES+1024*1024:raise ValueError("Wire directory budget")
    data=(root/"result.json").read_bytes()
    if len(data)>1024*1024:raise ValueError("Wire JSON budget")
    count=0;total=0
    array_data=inside(root,"arrays.bin").read_bytes()
    if len(array_data)>MAX_BYTES:raise ValueError("Wire array budget")
    def dec(v,depth=0):
        nonlocal count,total
        if depth>24:raise ValueError("Wire nesting")
        if isinstance(v,dict) and "$array" in v:
            count+=1
            if count>256 or set(v)!={"$array","offset","size","sha256"}:raise ValueError("Wire array count/record")
            # arrays.bin was resolved and read once above. Every descriptor
            # addresses that immutable byte snapshot, not another filesystem
            # path; repeating Windows path resolution per contour is costly.
            if v["$array"]!="arrays.bin":raise ValueError("Wire array path")
            offset=v["offset"];size=v["size"]
            if type(offset) is not int or type(size) is not int or min(offset,size)<0 or offset+size>len(array_data):raise ValueError("Wire array slice")
            data=array_data[offset:offset+size];total+=len(data)
            if total>MAX_BYTES or len(data)!=v["size"] or sha(data)!=v["sha256"]:raise ValueError("Wire array integrity")
            # Inspect NPY header before allocation.
            with io.BytesIO(data) as f:
                version=np.lib.format.read_magic(f)
                shape,fortran,dtype=np.lib.format._read_array_header(f,version)
                size=int(np.prod(shape,dtype=object))*dtype.itemsize
                if dtype.hasobject or size>MAX_BYTES or size<0:raise ValueError("NPY allocation budget")
            return np.load(io.BytesIO(data),allow_pickle=False)
        if isinstance(v,dict):return {k:dec(x,depth+1) for k,x in v.items()}
        if isinstance(v,list):return [dec(x,depth+1) for x in v]
        return v
    return dec(json.loads(data))
