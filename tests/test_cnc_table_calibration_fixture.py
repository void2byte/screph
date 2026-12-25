"""The table calibration target must build from files tracked in the repository."""
import cv2

from application_test_lab.cnc_vision.table_calibration import fixture


def test_table_target_uses_the_tracked_background(tmp_path):
    path, pixels, world = fixture(tmp_path)

    image = cv2.imread(str(path))
    assert image is not None and image.shape == (800, 1200, 3)
    assert len(pixels) == len(world) == 7
