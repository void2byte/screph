"""Consumer-owned planar measurements in original source pixels; no simulation dependency."""
import math
import numpy as np


def measure_quadrilateral(contour, incoming_roi_offset=(0, 0)):
    """Application-level 2D measurement of a generated Contours result.

    Returns source-image pixels, never metric/3D coordinates. Orientation is
    the long rectangle axis modulo 180 degrees; square orientation is ambiguous.
    Invalid/nonquadrilateral contours raise ValueError so consumers can reject.
    """
    import cv2
    points = np.asarray(contour, dtype=np.float32).reshape(-1, 2)
    offset = np.asarray(incoming_roi_offset, dtype=np.float32)
    if len(points) < 4 or offset.shape != (2,) or not np.isfinite(points).all() or not np.isfinite(offset).all():
        raise ValueError("Invalid contour or ROI offset")
    points = points + offset
    cvpoints = points.reshape(-1, 1, 2)
    perimeter = float(cv2.arcLength(cvpoints, True))
    quad = cv2.approxPolyDP(cvpoints, .03 * perimeter, True)
    if len(quad) != 4 or not cv2.isContourConvex(quad):
        raise ValueError("Contour is not a convex quadrilateral")
    rect = cv2.minAreaRect(cvpoints)
    short, long = sorted(float(v) for v in rect[1])
    if short < 1:
        raise ValueError("Degenerate quadrilateral")
    moments = cv2.moments(cvpoints)
    area = abs(float(moments["m00"]))
    if area < 1 or area / (short * long) < .70:
        raise ValueError("Degenerate or poorly filled quadrilateral")
    corners = cv2.boxPoints(rect)
    edges = np.roll(corners, -1, axis=0) - corners
    edge = edges[int(np.argmax(np.linalg.norm(edges, axis=1)))]
    angle = math.degrees(math.atan2(float(edge[1]), float(edge[0]))) % 180
    return {"coordinate_space": "source_image", "units": "px", "boundary_px": points.tolist(),
            "quadrilateral_px": quad.reshape(-1, 2).tolist(), "rotated_rectangle_px": corners.tolist(),
            "center_px": [moments["m10"] / moments["m00"], moments["m01"] / moments["m00"]],
            "area_px2": area, "perimeter_px": perimeter, "length_px": long, "width_px": short,
            "aspect_ratio": long / short, "orientation_deg": angle,
            "orientation_ambiguous": long / short < 1.10,
            "orientation_convention": "long axis, clockwise in image, modulo 180 degrees"}

