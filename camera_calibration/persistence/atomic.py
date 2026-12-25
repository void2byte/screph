"""Publication of bounded derived external optical files."""
import os
from pathlib import Path
import tempfile

from vision.calibration import CalibrationError


def publish_bytes(path, encoded):
    if not isinstance(encoded, bytes) or len(encoded) > 512_000:
        raise CalibrationError("External optical output exceeds size limit")
    destination = Path(path)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=destination.parent, prefix=".calibration-", suffix=".tmp", delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(encoded)
            stream.flush()
            os.fsync(stream.fileno())
        if temporary.read_bytes() != encoded:
            raise CalibrationError("External optical publication readback mismatch")
        os.replace(temporary, destination)
        temporary = None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
