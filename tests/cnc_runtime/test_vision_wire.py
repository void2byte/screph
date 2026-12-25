"""IPC arrays retain exact bytes and cannot redirect individual descriptors."""
import json
import numpy as np
import pytest
from cnc_runtime import vision_wire


def test_mixed_arrays_and_empty_diagnostics_round_trip(tmp_path):
    arrays=[np.arange(36,dtype=np.int32).reshape(6,6),np.zeros((0,2),np.float32),
            np.full((8,9),255,np.uint8)]
    vision_wire.write(tmp_path,{'arrays':arrays,'empty':None,'enabled':False})
    actual=vision_wire.read(tmp_path)
    assert actual['empty'] is None and actual['enabled'] is False
    for expected,received in zip(arrays,actual['arrays']):
        assert received.dtype==expected.dtype and np.array_equal(expected,received)


@pytest.mark.parametrize('name',['../arrays.bin','nested/arrays.bin','C:/arrays.bin'])
def test_array_descriptor_cannot_change_the_opened_file(tmp_path,name):
    vision_wire.write(tmp_path,np.arange(4,dtype=np.uint8))
    path=tmp_path/'result.json';record=json.loads(path.read_text())
    record['$array']=name;path.write_text(json.dumps(record))
    with pytest.raises(ValueError,match='Wire array path'):vision_wire.read(tmp_path)


def test_array_snapshot_still_requires_matching_digest(tmp_path):
    vision_wire.write(tmp_path,np.arange(4,dtype=np.uint8))
    path=tmp_path/'arrays.bin';data=bytearray(path.read_bytes());data[-1]^=1;path.write_bytes(data)
    with pytest.raises(ValueError,match='Wire array integrity'):vision_wire.read(tmp_path)
