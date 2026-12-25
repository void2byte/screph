from __future__ import annotations

from typing import Any


def _validate_occupancy_metadata_for_nav2(payload: dict[str, Any]) -> None:
    required = ("frame_id", "resolution", "origin", "unknown_policy")
    missing = [key for key in required if payload.get(key) in (None, "")]
    if missing:
        raise ValueError(
            "Ground robotics Nav2 export occupancy metadata is missing required "
            "fields: " + ", ".join(missing) + "."
        )
    unknown_policy = str(payload.get("unknown_policy") or "").strip()
    if unknown_policy not in {"preserve_unknown", "unknown_is_unknown"}:
        raise ValueError(
            "Ground robotics Nav2 export requires unknown occupancy preservation."
        )


def _nav2_map_yaml(payload: dict[str, Any]) -> str:
    image = str(payload.get("image") or "map.pgm")
    resolution = float(payload.get("resolution") or 0.0)
    origin = payload.get("origin")
    origin_values = _origin_values(origin)
    occupied_thresh = float(payload.get("occupied_thresh", 0.65) or 0.65)
    free_thresh = float(payload.get("free_thresh", 0.25) or 0.25)
    negate = int(payload.get("negate", 0) or 0)
    mode = str(payload.get("mode") or "trinary")
    return (
        f"image: {image}\n"
        f"mode: {mode}\n"
        f"resolution: {resolution:.9f}\n"
        "origin: "
        f"[{origin_values[0]:.9f}, {origin_values[1]:.9f}, {origin_values[2]:.9f}]\n"
        f"negate: {negate}\n"
        f"occupied_thresh: {occupied_thresh:.9f}\n"
        f"free_thresh: {free_thresh:.9f}\n"
    )


def _origin_values(value: Any) -> tuple[float, float, float]:
    if isinstance(value, dict):
        return (
            float(value.get("x", 0.0) or 0.0),
            float(value.get("y", 0.0) or 0.0),
            float(value.get("yaw", value.get("theta", 0.0)) or 0.0),
        )
    if isinstance(value, (list, tuple)) and len(value) >= 3:
        return (float(value[0]), float(value[1]), float(value[2]))
    raise ValueError("Ground robotics Nav2 export origin must contain x, y and yaw.")


def _point_xyz_rgb(row: dict[str, Any]) -> tuple[float, float, float, int | None]:
    position = row.get("position")
    if isinstance(position, dict):
        x_value = position.get("x")
        y_value = position.get("y")
        z_value = position.get("z")
    else:
        x_value = row.get("x")
        y_value = row.get("y")
        z_value = row.get("z")
    if x_value in (None, "") or y_value in (None, "") or z_value in (None, ""):
        raise ValueError(
            "Ground robotics PCD export requires x, y and z for every point."
        )
    rgb = row.get("rgb")
    if rgb in (None, ""):
        rgb_value = None
    elif isinstance(rgb, dict):
        rgb_value = (
            (int(rgb.get("r", 0) or 0) << 16)
            | (int(rgb.get("g", 0) or 0) << 8)
            | int(rgb.get("b", 0) or 0)
        )
    else:
        rgb_value = int(rgb)
    return (float(x_value), float(y_value), float(z_value), rgb_value)


def _pcd_ascii(points: list[tuple[float, float, float, int | None]]) -> str:
    has_rgb = any(point[3] is not None for point in points)
    fields = "x y z rgb" if has_rgb else "x y z"
    size = "4 4 4 4" if has_rgb else "4 4 4"
    type_line = "F F F U" if has_rgb else "F F F"
    count = "1 1 1 1" if has_rgb else "1 1 1"
    header = (
        "# .PCD v0.7 - Point Cloud Data file format\n"
        "VERSION 0.7\n"
        f"FIELDS {fields}\n"
        f"SIZE {size}\n"
        f"TYPE {type_line}\n"
        f"COUNT {count}\n"
        f"WIDTH {len(points)}\n"
        "HEIGHT 1\n"
        "VIEWPOINT 0 0 0 1 0 0 0\n"
        f"POINTS {len(points)}\n"
        "DATA ascii\n"
    )
    lines = []
    for x_value, y_value, z_value, rgb_value in points:
        if has_rgb:
            lines.append(
                f"{x_value:.9f} {y_value:.9f} {z_value:.9f} {int(rgb_value or 0)}"
            )
        else:
            lines.append(f"{x_value:.9f} {y_value:.9f} {z_value:.9f}")
    return header + "\n".join(lines) + "\n"
