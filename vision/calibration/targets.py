"""Generate target pixels; printable documents are owned by target_documents."""
import cv2
import numpy as np

from .contracts import CalibrationError, TargetSpec
from .detection import target_board


def target_image(target: TargetSpec, *, pixels_per_square=120, margin_squares=1):
    if type(pixels_per_square) is not int or not 24 <= pixels_per_square <= 512 or margin_squares != 1:
        raise CalibrationError("Target needs 24–512 pixels per square and a one-square margin")
    columns = (2 * target.columns if target.kind == "circles_asymmetric" else target.columns) + (target.kind == "checkerboard")
    rows = target.rows + (target.kind == "checkerboard")
    width, height = columns*pixels_per_square, rows*pixels_per_square
    if (width+2*pixels_per_square)*(height+2*pixels_per_square) > 32_000_000:
        raise CalibrationError("Printed target exceeds 32 megapixels")
    if target.kind == "charuco":
        board = target_board(target).generateImage((width, height), marginSize=0, borderBits=1)
    elif target.kind.startswith("circles_"):
        board = np.full((height, width), 255, dtype=np.uint8)
        for y in range(target.rows):
            for x in range(target.columns):
                cx = (2 * x + y % 2 if target.kind == "circles_asymmetric" else x) + .5
                cv2.circle(board, (round(cx * pixels_per_square), round((y + .5) * pixels_per_square)),
                           round(.2 * pixels_per_square), 0, -1, cv2.LINE_AA)
    else:
        board = np.kron((np.indices((rows, columns)).sum(axis=0) % 2)*255,
                        np.ones((pixels_per_square, pixels_per_square), np.uint8)).astype(np.uint8)
    return np.pad(board, pixels_per_square, constant_values=255)


