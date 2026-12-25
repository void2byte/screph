"""Session-scoped configuration exchange; never transfers or starts machining."""
import hashlib
import io
import json
import os
from pathlib import Path
import uuid
import numpy as np

SCHEMA='screph.cnc-authoring.v1'
ROLES=('work_area','stock','fixture','exclusion')
MAX_IMAGE=32*1024*1024


def write_json(path,document):
    path=Path(path);temporary=path.with_suffix('.pending')
    temporary.write_text(json.dumps(document,ensure_ascii=False,allow_nan=False),encoding='utf-8')
    os.replace(temporary,path)


def read_json(path):
    path=Path(path)
    if path.is_symlink() or path.stat().st_size>16384:raise ValueError('Invalid authoring message')
    return json.loads(path.read_text(encoding='utf-8'))


def create_session(root):
    root=Path(root);root.mkdir(exist_ok=False)
    session={'schema':SCHEMA,'session':uuid.uuid4().hex}
    write_json(root/'session.json',session)
    return session


def request(root,role,frame):
    root=Path(root);session=read_json(root/'session.json')
    if session.get('schema')!=SCHEMA or role not in ROLES:raise ValueError('Unsupported authoring session/role')
    if frame.dtype!=np.uint8 or frame.ndim!=3 or frame.shape[2]!=3 or frame.nbytes>MAX_IMAGE:raise ValueError('Authoring requires a bounded BGR camera frame')
    identity=uuid.uuid4().hex;name='frame-'+identity+'.npy'
    buffer=io.BytesIO();np.save(buffer,frame,allow_pickle=False);data=buffer.getvalue()
    (root/name).write_bytes(data)
    document={**session,'request':identity,'role':role,'frame':name,'sha256':hashlib.sha256(data).hexdigest(),'shape':list(frame.shape)}
    write_json(root/'request.json',document)
    return document


def load_frame(root,document,session):
    if set(document)!={'schema','session','request','role','frame','sha256','shape'} or any(document.get(k)!=v for k,v in session.items()):raise ValueError('Authoring session changed')
    identity=document['request']
    if not isinstance(identity,str) or len(identity)!=32 or any(c not in '0123456789abcdef' for c in identity):raise ValueError('Invalid request identity')
    if document['role'] not in ROLES or document['frame']!='frame-'+identity+'.npy':raise ValueError('Invalid authoring role/path')
    path=Path(root)/document['frame']
    if path.is_symlink() or path.stat().st_size>MAX_IMAGE+4096:raise ValueError('Oversized or linked frame')
    data=path.read_bytes()
    if hashlib.sha256(data).hexdigest()!=document['sha256']:raise ValueError('Authoring frame changed')
    frame=np.load(io.BytesIO(data),allow_pickle=False)
    if frame.dtype!=np.uint8 or frame.ndim!=3 or frame.shape[2]!=3 or list(frame.shape)!=document['shape'] or frame.nbytes>MAX_IMAGE:raise ValueError('Authoring frame contract')
    frame.flags.writeable=False
    return frame
