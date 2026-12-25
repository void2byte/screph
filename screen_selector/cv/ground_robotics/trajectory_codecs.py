from __future__ import annotations

from typing import Any


def _tum_line(row: dict[str, Any]) -> str:
    timestamp = _timestamp_seconds(row)
    position = _position_xyz(row)
    orientation = _orientation_xyzw(row)
    return (
        f"{timestamp:.9f} "
        f"{position[0]:.9f} {position[1]:.9f} {position[2]:.9f} "
        f"{orientation[0]:.9f} {orientation[1]:.9f} "
        f"{orientation[2]:.9f} {orientation[3]:.9f}"
    )


def _kitti_pose_line(row: dict[str, Any]) -> str:
    position = _position_xyz(row)
    qx, qy, qz, qw = _orientation_xyzw(row)
    rotation = _quaternion_to_rotation_matrix(qx, qy, qz, qw)
    values = (
        rotation[0][0],
        rotation[0][1],
        rotation[0][2],
        position[0],
        rotation[1][0],
        rotation[1][1],
        rotation[1][2],
        position[1],
        rotation[2][0],
        rotation[2][1],
        rotation[2][2],
        position[2],
    )
    return " ".join(f"{value:.9f}" for value in values)


def _quaternion_to_rotation_matrix(
    qx: float,
    qy: float,
    qz: float,
    qw: float,
) -> tuple[tuple[float, float, float], ...]:
    norm = (qx * qx + qy * qy + qz * qz + qw * qw) ** 0.5
    if norm <= 0.0:
        raise ValueError("Ground robotics KITTI export requires non-zero quaternion.")
    x = qx / norm
    y = qy / norm
    z = qz / norm
    w = qw / norm
    return (
        (
            1.0 - 2.0 * (y * y + z * z),
            2.0 * (x * y - z * w),
            2.0 * (x * z + y * w),
        ),
        (
            2.0 * (x * y + z * w),
            1.0 - 2.0 * (x * x + z * z),
            2.0 * (y * z - x * w),
        ),
        (
            2.0 * (x * z - y * w),
            2.0 * (y * z + x * w),
            1.0 - 2.0 * (x * x + y * y),
        ),
    )


def _timestamp_seconds(row: dict[str, Any]) -> float:
    for key, scale in (
        ("timestamp_s", 1.0),
        ("timestamp_sec", 1.0),
        ("time_s", 1.0),
        ("timestamp_ms", 0.001),
        ("time_ms", 0.001),
        ("timestamp_ns", 0.000000001),
        ("time_ns", 0.000000001),
    ):
        value = row.get(key)
        if value not in (None, ""):
            return float(value) * scale
    raise ValueError("Ground robotics TUM export requires pose timestamp.")


def _position_xyz(row: dict[str, Any]) -> tuple[float, float, float]:
    position = row.get("position")
    if isinstance(position, dict):
        return (
            float(position.get("x", 0.0) or 0.0),
            float(position.get("y", 0.0) or 0.0),
            float(position.get("z", 0.0) or 0.0),
        )
    return (
        float(row.get("x", 0.0) or 0.0),
        float(row.get("y", 0.0) or 0.0),
        float(row.get("z", 0.0) or 0.0),
    )


def _orientation_xyzw(row: dict[str, Any]) -> tuple[float, float, float, float]:
    orientation = row.get("orientation")
    if isinstance(orientation, dict):
        return (
            _float_or_default(orientation.get("qx", orientation.get("x")), 0.0),
            _float_or_default(orientation.get("qy", orientation.get("y")), 0.0),
            _float_or_default(orientation.get("qz", orientation.get("z")), 0.0),
            _float_or_default(orientation.get("qw", orientation.get("w")), 1.0),
        )
    return (
        _float_or_default(row.get("qx"), 0.0),
        _float_or_default(row.get("qy"), 0.0),
        _float_or_default(row.get("qz"), 0.0),
        _float_or_default(row.get("qw"), 1.0),
    )


def _float_or_default(value: Any, default: float) -> float:
    if value in (None, ""):
        return default
    return float(value)


def _trajectory_coordinate_contract(rows: list[dict[str, Any]]) -> dict[str, Any]:
    first = rows[0]
    return {
        "frame_id": str(first.get("frame_id") or "map"),
        "child_frame_id": str(first.get("child_frame_id") or "base_link"),
        "timestamp_policy": "source_timestamp",
        "transform_ref": str(
            first.get("transform_ref")
            or first.get("transform_snapshot_ref")
            or "calibration/transform_tree.json"
        ),
        "pose_format": "tx_ty_tz_qx_qy_qz_qw",
    }
