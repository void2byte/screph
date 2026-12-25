"""Protocol and adapter semantics without downloading or executing heavy models."""
from __future__ import annotations

from dataclasses import replace
import io
import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from vision.sequence_models.contracts import SequenceModelConfig, PROTOCOL_VERSION
from vision.sequence_models.worker import serve_stream
from vision.sequence_models.backends import flow_prediction, require_versions


def config(tmp_path, adapter="torchvision.raft_small", model="raft-small"):
    return SequenceModelConfig(adapter,model,str(tmp_path/"weights.pt"),"a"*64,"cpu",{})


def command(event, **fields):
    return json.dumps({"event":event,"protocol_version":PROTOCOL_VERSION,**fields}).encode()+b"\n"


def serve(tmp_path, monkeypatch, commands, *, adapter="torchvision.raft_small", model="raft-small"):
    monkeypatch.chdir(tmp_path)
    (tmp_path/"frame.bgr").write_bytes(bytes(range(18)))
    conf = config(tmp_path,adapter,model)
    calls = []
    class Backend:
        provenance = {"adapter_id":adapter,"model_id":model,"device":"cpu","checkpoint_sha256":"a"*64,
                      "parameters":dict(conf.parameters)}
        def process(self,image):
            calls.append(image.copy())
            return {"kind":"flow","width":3,"height":2,"empty":True,"vectors":[]}
        def reset(self,reason): calls.append(reason)
        def close(self): calls.append("closed")
        def segment_video(self,directory,box,count,output):
            for index in range(count):
                yield {"frame_index":index,"mask_path":str(output/f"mask-{index:06d}.png")}
    incoming = command("load",configuration=conf.to_document(),private_root=str(tmp_path),frame_capacity=18)
    output = io.BytesIO()
    code = serve_stream(io.BytesIO(incoming+b"".join(commands)),output,backend_factory=lambda *_:Backend())
    return code,[json.loads(line) for line in output.getvalue().splitlines()],calls


def test_worker_process_reset_stop_and_bgr_identity(tmp_path,monkeypatch):
    code,events,calls = serve(tmp_path,monkeypatch,[command("process",width=3,height=2,frame_bytes=18),
        command("reset",reason="discontinuity"),command("stop",reason="completed")])
    assert code == 0
    assert [e["event"] for e in events] == ["hello","ready","prediction","reset","stopped"]
    np.testing.assert_array_equal(calls[0],np.arange(18,dtype=np.uint8).reshape(2,3,3))
    assert calls[1:] == ["discontinuity","closed"]


@pytest.mark.parametrize("bad",[
    command("process",width=3,height=2,frame_bytes=17),
    command("process",width=True,height=2,frame_bytes=18),
    command("process",width=3,height=2,frame_bytes=18,untrusted=True),
    b'{"event":"process","protocol_version":"1.0","width":NaN}\n',
    command("stop",reason="contains spaces"),
])
def test_worker_rejects_invalid_command_before_inference(tmp_path,monkeypatch,bad):
    code,events,calls = serve(tmp_path,monkeypatch,[bad])
    assert code == 1 and events[-1]["event"] == "error"
    assert calls == ["closed"]


def test_worker_streams_offline_masks_and_completion(tmp_path,monkeypatch):
    code,events,calls = serve(tmp_path,monkeypatch,[command("segment_video",video_dir=str(tmp_path),
        seed_bbox_xywh=[0,0,1,1],frame_count=2),command("stop",reason="completed")],adapter="meta.sam2",model="sam2.1-tiny")
    assert code == 0
    assert [e["event"] for e in events] == ["hello","ready","mask","mask","video_complete","stopped"]
    assert [e["observation"]["frame_index"] for e in events if e["event"] == "mask"] == [0,1]


def test_flow_vectors_zero_limit_and_direction_from_mean_displacement():
    field = np.array([[[-4,-4]],[[-0.1,0.1]]],dtype=np.float32)
    result = flow_prediction(field,{"grid_step":1,"max_vectors":0})
    assert result["vectors"] == []
    assert result["mean_dx"] == -4 and abs(abs(result["mean_angle_radians"])-np.pi) < 1e-6
    assert result["coordinate_space"] == "processed_pixels"
    assert result["mean_magnitude"] > 4


def test_configuration_is_closed_and_copied(tmp_path):
    parameters = {"max_vectors":0}
    conf = SequenceModelConfig("torchvision.raft_small","raft-small",str(tmp_path/"a"),"a"*64,"cpu",parameters)
    parameters["max_vectors"] = 4
    assert conf.parameters["max_vectors"] == 0
    with pytest.raises(TypeError): conf.parameters["max_vectors"] = 4
    with pytest.raises(ValueError): replace(conf,device="auto")
    with pytest.raises(ValueError): replace(conf,parameters={"unknown":True})
    with pytest.raises(ValueError): replace(conf,parameters={"max_vectors":True})


def test_wrong_packages_rejected_before_model_import(monkeypatch):
    monkeypatch.setattr("vision.sequence_models.backends.metadata.version",lambda package:"2.5.0")
    with pytest.raises(RuntimeError,match="torch version"):
        require_versions("torchvision.raft_small")


@pytest.mark.parametrize("adapter",["ultralytics.bytetrack","ultralytics.botsort","meta.sam2"])
def test_all_model_adapters_require_exact_torchvision(monkeypatch,adapter):
    versions = {"torch":"2.6.0","torchvision":"0.20.0","ultralytics":"8.3.181","lap":"0.5.12"}
    monkeypatch.setattr("vision.sequence_models.backends.metadata.version",versions.__getitem__)
    with pytest.raises(RuntimeError,match="torchvision version"):
        require_versions(adapter)


def test_ready_provenance_records_actual_interpreter_identity(tmp_path,monkeypatch):
    import hashlib
    import platform
    import sys
    from vision.sequence_models import assets,backends
    content = b"approved synthetic test weights"
    digest = hashlib.sha256(content).hexdigest()
    asset = SimpleNamespace(adapter_ids=("torchvision.raft_small",),sha256=digest,size_bytes=len(content),filename="approved.pth")
    monkeypatch.setattr(assets,"sequence_model_asset",lambda _:asset)
    monkeypatch.setattr(backends,"require_versions",lambda _:{"torch":"2.6.0+cpu","torchvision":"0.21.0+cpu"})
    monkeypatch.setattr(backends,"RaftBackend",lambda *_:SimpleNamespace())
    monkeypatch.setitem(sys.modules,"torch",SimpleNamespace(cuda=SimpleNamespace(is_available=lambda:False)))
    checkpoint = tmp_path/"source.pth"
    checkpoint.write_bytes(content)
    spool = tmp_path/"private"
    spool.mkdir()
    conf = SequenceModelConfig("torchvision.raft_small","raft-small",str(checkpoint),digest,"cpu",{})
    backend = backends.create_backend(conf,spool)
    receipt = backend.provenance["runtime_interpreter"]
    assert receipt == {"version":sys.version,"implementation":sys.implementation.name,
        "cache_tag":sys.implementation.cache_tag,"system":platform.system(),"machine":platform.machine()}
    assert backend.provenance["package_versions"]["torch"] == "2.6.0+cpu"
    assert (spool/asset.filename).read_bytes() == content


def test_checkpoint_snapshot_rejects_non_catalog_digest(tmp_path,monkeypatch):
    from vision.sequence_models import backends,assets
    asset = SimpleNamespace(adapter_ids=("torchvision.raft_small",),sha256="b"*64,size_bytes=3,filename="weights.pt")
    monkeypatch.setattr(assets,"sequence_model_asset",lambda _:asset)
    (tmp_path/"weights.pt").write_bytes(b"abc")
    spool = tmp_path/"private"
    spool.mkdir()
    with pytest.raises(RuntimeError,match="approved model"):
        backends.create_backend(config(tmp_path),spool)
    assert list(spool.iterdir()) == []


def test_raft_bgr_normalization_padding_crop_and_reset(tmp_path):
    torch = pytest.importorskip("torch")
    from vision.sequence_models.backends import RaftBackend
    backend = RaftBackend.__new__(RaftBackend)
    backend.config = config(tmp_path)
    backend.previous = backend.previous_shape = None
    calls = []
    class Model:
        def __call__(self,previous,current,**kwargs):
            calls.append((previous,current,kwargs))
            output = torch.zeros((1,2,128,128))
            output[:,0] = 4
            return [output]
    backend.model = Model()
    image = np.zeros((10,15,3),dtype=np.uint8)
    image[:,:,2] = 255
    assert backend.process(image)["empty"] is True
    result = backend.process(image)
    assert result["mean_dx"] == 4 and (result["width"],result["height"]) == (15,10)
    assert calls[0][0].shape == (1,3,128,128)
    assert calls[0][0][0,:,0,0].tolist() == [1,-1,-1]
    backend.reset("discontinuity")
    assert backend.process(image)["empty"] is True
    assert backend.process(image[:9])["empty"] is True


def test_sam2_bbox_prompt_frozen_frames_mask_and_reset(tmp_path):
    torch = pytest.importorskip("torch")
    cv2 = pytest.importorskip("cv2")
    from vision.sequence_models.backends import Sam2Backend
    frames = tmp_path/"source"
    frames.mkdir()
    for index in range(2):
        assert cv2.imwrite(str(frames/f"{index:06d}.jpg"),np.zeros((8,10,3),dtype=np.uint8))
    output = tmp_path/"masks"
    output.mkdir()
    seen = {}
    class Predictor:
        def init_state(self,**kwargs): seen["init"] = kwargs; return {}
        def add_new_points_or_box(self,**kwargs): seen["prompt"] = kwargs
        def propagate_in_video(self,state,**kwargs):
            seen["propagate"] = kwargs
            for index in range(2):
                yield index,["screph-selected-instance"],torch.ones((1,1,8,10))
        def reset_state(self,state): seen["reset"] = True
    backend = Sam2Backend.__new__(Sam2Backend)
    backend.config = config(tmp_path,"meta.sam2","sam2.1-tiny")
    backend.predictor = Predictor()
    backend.state = None
    rows = list(backend.segment_video(frames,[1,2,3,4],2,output))
    np.testing.assert_array_equal(seen["prompt"]["box"],[1,2,4,6])
    assert Path(seen["init"]["video_path"]) != frames
    assert seen["propagate"]["max_frame_num_to_track"] == 1
    assert seen["reset"] and len(rows) == 2
    assert rows[0]["coverage"] == 1 and rows[0]["size_bytes"] > 0
    assert cv2.imread(rows[0]["mask_path"],cv2.IMREAD_GRAYSCALE).shape == (8,10)


def test_sam2_source_receipt_detects_modified_missing_and_extra_source(tmp_path):
    import hashlib
    from vision.sequence_models.sam2_source_identity import verify_sam2_source
    package = tmp_path/"sam2"
    package.mkdir()
    init = package/"__init__.py"
    init.write_bytes(b"# exact pinned implementation")
    yaml = package/"config.yaml"
    yaml.write_bytes(b"model: tiny")
    hashes = {"sam2/__init__.py":hashlib.sha256(init.read_bytes()).hexdigest(),
              "sam2/config.yaml":hashlib.sha256(yaml.read_bytes()).hexdigest()}
    distribution = SimpleNamespace(version="1.0",locate_file=lambda name:tmp_path/name)
    receipt = verify_sam2_source(distribution,expected_hashes=hashes,import_origin=str(init))
    assert receipt["verified_source_files"] == 2
    yaml.write_bytes(b"model: changed")
    with pytest.raises(RuntimeError,match="digest"):
        verify_sam2_source(distribution,expected_hashes=hashes,import_origin=str(init))
    yaml.unlink()
    with pytest.raises(RuntimeError,match="closure"):
        verify_sam2_source(distribution,expected_hashes=hashes,import_origin=str(init))
    yaml.write_bytes(b"model: tiny")
    (package/"injected.py").write_bytes(b"# unexpected")
    with pytest.raises(RuntimeError,match="closure"):
        verify_sam2_source(distribution,expected_hashes=hashes,import_origin=str(init))


def test_importing_sequence_contracts_and_worker_does_not_import_ml_libraries(tmp_path):
    import subprocess
    import sys
    code = "import sys; import vision.sequence_models.worker; assert not ({'torch','torchvision','ultralytics','sam2'} & set(sys.modules))"
    completed = subprocess.run([sys.executable,"-c",code],capture_output=True,text=True,timeout=20)
    assert completed.returncode == 0, completed.stderr
