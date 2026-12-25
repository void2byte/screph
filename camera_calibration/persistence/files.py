"""Standalone profile publication: bounded read, stage, fsync, readback, replace."""
import os
from pathlib import Path
import tempfile

from vision.calibration import CalibrationError
from camera_calibration.domain import CalibrationProfile
from .codec import MAX_PROFILE_BYTES, decode_profile, encode_profile


def load_profile(path) -> CalibrationProfile:
    with Path(path).open("rb") as stream:
        encoded = stream.read(MAX_PROFILE_BYTES + 1)
    return decode_profile(encoded)


def save_profile(path, profile: CalibrationProfile) -> None:
    destination = Path(path)
    encoded = encode_profile(profile)
    # Validate the complete serialized transaction before touching destination.
    if decode_profile(encoded) != profile:
        raise CalibrationError("Profile serialization readback mismatch")
    staging = None
    try:
        with tempfile.NamedTemporaryFile(mode="wb", dir=destination.parent, prefix=".screph-calibration-", suffix=".tmp", delete=False) as stream:
            staging = Path(stream.name)
            stream.write(encoded)
            stream.flush()
            os.fsync(stream.fileno())
        if load_profile(staging) != profile:
            raise CalibrationError("Staged profile readback mismatch")
        os.replace(staging, destination)
        staging = None
        if load_profile(destination) != profile:
            raise CalibrationError("Published profile readback mismatch")
    finally:
        if staging is not None:
            staging.unlink(missing_ok=True)
