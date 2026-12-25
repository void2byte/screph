"""Provider-owned schemas for bounded temporal result presentation."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any, Mapping


class TemporalOutputAlignment(str, Enum):
    FRAME = "frame"
    PAIR = "pair"
    WINDOW = "window"
    SEGMENT = "segment"
    GLOBAL = "global"


class TemporalPresentationKind(str, Enum):
    TABLE = "table"
    PLOT = "plot"
    CANVAS = "canvas"
    TRAJECTORY = "trajectory"


class TemporalValueKind(str, Enum):
    FLOAT = "float"
    INTEGER = "integer"
    BOOLEAN = "boolean"
    TEXT = "text"


@dataclass(frozen=True, slots=True)
class TemporalEventContract:
    """Provider-owned state-machine binding for one temporal event stream."""

    event_id_path: str
    event_type_path: str
    state_path: str
    begin_state: str = "begin"
    active_state: str = "active"
    end_state: str = "end"
    inactive_state: str = "inactive"

    def __post_init__(self) -> None:
        paths = {
            name: str(getattr(self, name) or "").strip()
            for name in (
                "event_id_path",
                "event_type_path",
                "state_path",
            )
        }
        if any(
            not value or any(not part for part in value.split("."))
            for value in paths.values()
        ):
            raise ValueError("Temporal event contract paths are invalid.")
        states = {
            name: str(getattr(self, name) or "").strip()
            for name in (
                "begin_state",
                "active_state",
                "end_state",
                "inactive_state",
            )
        }
        if any(not value for value in states.values()) or len(
            set(states.values())
        ) != len(states):
            raise ValueError(
                "Temporal event states must be non-empty and distinct."
            )
        for name, value in {**paths, **states}.items():
            object.__setattr__(self, name, value)

    def to_dict(self) -> dict[str, str]:
        return {
            "event_id_path": self.event_id_path,
            "event_type_path": self.event_type_path,
            "state_path": self.state_path,
            "begin_state": self.begin_state,
            "active_state": self.active_state,
            "end_state": self.end_state,
            "inactive_state": self.inactive_state,
        }

    @classmethod
    def from_mapping(
        cls,
        value: Mapping[str, Any],
    ) -> "TemporalEventContract":
        if not isinstance(value, Mapping):
            raise TypeError(
                "Temporal event contract payload must be a mapping."
            )
        return cls(
            event_id_path=str(value.get("event_id_path") or ""),
            event_type_path=str(value.get("event_type_path") or ""),
            state_path=str(value.get("state_path") or ""),
            begin_state=str(value.get("begin_state") or ""),
            active_state=str(value.get("active_state") or ""),
            end_state=str(value.get("end_state") or ""),
            inactive_state=str(value.get("inactive_state") or ""),
        )


@dataclass(frozen=True, slots=True)
class TemporalEventInterval:
    """Typed bounded event interval shared by non-Qt temporal consumers."""

    event_id: str
    event_type: str
    start_frame: int
    end_frame: int
    first_sequence: int
    last_sequence: int
    observation_count: int
    terminal_state: str
    clipped_before: bool = False
    clipped_after: bool = False
    selected: bool = False

    def __post_init__(self) -> None:
        if not str(self.event_id or "").strip():
            raise ValueError("Temporal event_id must not be empty.")
        if not str(self.event_type or "").strip():
            raise ValueError("Temporal event_type must not be empty.")
        if self.start_frame < 0 or self.end_frame < self.start_frame:
            raise ValueError("Temporal event frame interval is invalid.")
        if (
            self.first_sequence < 0
            or self.last_sequence < self.first_sequence
        ):
            raise ValueError("Temporal event sequence interval is invalid.")
        if self.observation_count <= 0:
            raise ValueError("Temporal event observation_count must be positive.")
        if not str(self.terminal_state or "").strip():
            raise ValueError("Temporal event terminal_state is required.")


def project_temporal_event_intervals(
    schema: "TemporalOutputSchema",
    projections: tuple[object, ...],
    *,
    input_start: int,
    input_end: int,
    anchor_frame: int,
) -> tuple[tuple[TemporalEventInterval, ...], tuple[str, ...]]:
    """Project one bounded temporal event stream without exposing payloads."""

    if not isinstance(schema, TemporalOutputSchema):
        raise TypeError("schema must be a TemporalOutputSchema.")
    contract = schema.event
    if contract is None:
        return (), ("event_contract_missing",)
    fields_by_path = {field.path: field for field in schema.fields}
    if any(
        path not in fields_by_path
        for path in (
            contract.event_id_path,
            contract.event_type_path,
            contract.state_path,
        )
    ):
        return (), ("event_contract_fields_missing",)
    indexes = {
        "event_id": contract.event_id_path,
        "event_type": contract.event_type_path,
        "state": contract.state_path,
    }
    buckets: dict[str, dict[str, Any]] = {}
    issues: list[str] = []
    for projection in sorted(
        tuple(projections or ()),
        key=lambda item: (
            int(getattr(item, "sequence_number", -1)),
            int(getattr(item, "timeline_frame_index", -1)),
        ),
    ):
        frame_index = int(getattr(projection, "timeline_frame_index", -1))
        sequence_number = int(getattr(projection, "sequence_number", -1))
        if frame_index < 0 or sequence_number < 0:
            issues.append("event_alignment_invalid")
            continue
        if frame_index < input_start or frame_index > input_end:
            continue
        for observation in tuple(
            getattr(projection, "observations", ()) or ()
        ):
            if (
                str(getattr(observation, "output_kind", "") or "").strip()
                != schema.output_kind
            ):
                continue
            payload = getattr(observation, "payload", {})
            if not isinstance(payload, Mapping):
                issues.append("event_payload_not_mapping")
                continue
            payload_schema = str(payload.get("schema_version") or "").strip()
            if payload_schema and payload_schema != schema.schema_version:
                issues.append("event_schema_mismatch")
                continue
            coordinate_space = str(
                payload.get("coordinate_space") or ""
            ).strip()
            if (
                coordinate_space
                and coordinate_space != schema.coordinate_space
            ):
                issues.append("event_coordinate_space_mismatch")
                continue
            clock_domain = str(payload.get("clock_domain") or "").strip()
            if clock_domain and clock_domain != schema.clock_domain:
                issues.append("event_clock_domain_mismatch")
                continue
            declared_units = payload.get("units")
            if isinstance(declared_units, Mapping) and any(
                str(declared_units.get(field.path) or "").strip()
                and str(declared_units.get(field.path) or "").strip()
                != field.unit
                for field in schema.fields
                if field.unit
            ):
                issues.append("event_units_mismatch")
                continue
            values: dict[str, object] = {}
            missing = False
            for key, path in indexes.items():
                value, present = _event_payload_value(payload, path)
                if not present:
                    missing = True
                    break
                values[key] = value
            if missing:
                issues.append("event_identity_invalid")
                continue
            event_id = values["event_id"]
            event_type = values["event_type"]
            state = values["state"]
            if not all(
                isinstance(value, str) and value.strip()
                for value in (event_id, event_type, state)
            ):
                issues.append("event_identity_invalid")
                continue
            event_id = str(event_id).strip()
            event_type = str(event_type).strip()
            state = str(state).strip()
            if state not in {
                contract.begin_state,
                contract.active_state,
                contract.end_state,
                contract.inactive_state,
            }:
                issues.append("event_state_invalid")
                continue
            if state == contract.inactive_state:
                continue
            bucket = buckets.get(event_id)
            if bucket is None:
                bucket = {
                    "event_type": event_type,
                    "frames": [],
                    "sequences": [],
                    "states": [],
                }
                buckets[event_id] = bucket
            elif bucket["event_type"] != event_type:
                issues.append("event_type_mismatch")
                continue
            states = bucket["states"]
            if states and states[-1] == contract.end_state:
                issues.append("event_state_order_invalid")
                continue
            if state == contract.begin_state and states:
                issues.append("event_state_order_invalid")
                continue
            bucket["frames"].append(frame_index)
            bucket["sequences"].append(sequence_number)
            states.append(state)

    intervals: list[TemporalEventInterval] = []
    for event_id, bucket in sorted(
        buckets.items(),
        key=lambda item: (min(item[1]["frames"]), item[0]),
    ):
        frames = tuple(int(item) for item in bucket["frames"])
        sequences = tuple(int(item) for item in bucket["sequences"])
        states = tuple(str(item) for item in bucket["states"])
        if not frames or not sequences or not states:
            continue
        intervals.append(
            TemporalEventInterval(
                event_id=event_id,
                event_type=str(bucket["event_type"]),
                start_frame=min(frames),
                end_frame=max(frames),
                first_sequence=min(sequences),
                last_sequence=max(sequences),
                observation_count=len(frames),
                terminal_state=states[-1],
                clipped_before=(
                    states[0] != contract.begin_state
                    and min(frames) == input_start
                ),
                clipped_after=(
                    states[-1] != contract.end_state
                    and max(frames) == input_end
                ),
                selected=(
                    min(frames) <= anchor_frame <= max(frames)
                ),
            )
        )
    return tuple(intervals), tuple(dict.fromkeys(issues))


def _event_payload_value(
    payload: Mapping[str, Any],
    path: str,
) -> tuple[object, bool]:
    current: object = payload
    for segment in path.split("."):
        if not isinstance(current, Mapping) or segment not in current:
            return None, False
        current = current[segment]
    return current, True


@dataclass(frozen=True, slots=True)
class TemporalTransform2DContract:
    """Exact payload binding for one selected 2D transform."""

    path: str
    transform_kind: str
    model: str
    direction: str
    source_space: str
    target_space: str
    translation_unit: str
    rotation_unit: str
    frame_convention: str

    def __post_init__(self) -> None:
        values = {
            name: str(getattr(self, name) or "").strip()
            for name in (
                "path",
                "transform_kind",
                "model",
                "direction",
                "source_space",
                "target_space",
                "translation_unit",
                "rotation_unit",
                "frame_convention",
            )
        }
        path = values["path"]
        if not path or any(not segment for segment in path.split(".")):
            raise ValueError("Temporal 2D transform path is invalid.")
        if values["transform_kind"] != "image_2d":
            raise ValueError(
                "Only explicit image_2d transforms are supported by this "
                "contract."
            )
        if values["model"] not in {"translation", "similarity"}:
            raise ValueError(
                "Temporal 2D transform contract supports only translation "
                "or similarity models."
            )
        if values["direction"] not in {
            "source_to_target",
            "target_to_source",
        }:
            raise ValueError("Temporal 2D transform direction is invalid.")
        if values["rotation_unit"] != "rad":
            raise ValueError(
                "Temporal 2D transform rotation unit must be rad."
            )
        if values["translation_unit"] != "px" or any(
            not values[name].endswith("_px")
            for name in ("source_space", "target_space")
        ):
            raise ValueError(
                "The supported image_2d transform contract requires explicit "
                "pixel spaces and px translation units."
            )
        for name, normalized in values.items():
            if not normalized:
                raise ValueError(
                    f"Temporal 2D transform {name} must not be empty."
                )
            object.__setattr__(self, name, normalized)

    def to_dict(self) -> dict[str, str]:
        return {
            "path": self.path,
            "transform_kind": self.transform_kind,
            "model": self.model,
            "direction": self.direction,
            "source_space": self.source_space,
            "target_space": self.target_space,
            "translation_unit": self.translation_unit,
            "rotation_unit": self.rotation_unit,
            "frame_convention": self.frame_convention,
        }

    @classmethod
    def from_mapping(
        cls,
        value: Mapping[str, Any],
    ) -> "TemporalTransform2DContract":
        if not isinstance(value, Mapping):
            raise TypeError(
                "Temporal 2D transform contract payload must be a mapping."
            )
        return cls(
            path=str(value.get("path") or ""),
            transform_kind=str(value.get("transform_kind") or ""),
            model=str(value.get("model") or ""),
            direction=str(value.get("direction") or ""),
            source_space=str(value.get("source_space") or ""),
            target_space=str(value.get("target_space") or ""),
            translation_unit=str(value.get("translation_unit") or ""),
            rotation_unit=str(value.get("rotation_unit") or ""),
            frame_convention=str(value.get("frame_convention") or ""),
        )


@dataclass(frozen=True, slots=True)
class TemporalPose3DContract:
    """Exact payload binding for one calibrated SE(3) camera pose."""

    path: str
    pose_kind: str
    direction: str
    source_space: str
    target_space: str
    translation_unit: str
    rotation_unit: str
    scale_status: str
    frame_convention: str
    trajectory_x_axis: str
    trajectory_y_axis: str

    def __post_init__(self) -> None:
        values = {
            name: str(getattr(self, name) or "").strip()
            for name in (
                "path",
                "pose_kind",
                "direction",
                "source_space",
                "target_space",
                "translation_unit",
                "rotation_unit",
                "scale_status",
                "frame_convention",
                "trajectory_x_axis",
                "trajectory_y_axis",
            )
        }
        path = values["path"]
        if not path or any(not segment for segment in path.split(".")):
            raise ValueError("Temporal 3D pose path is invalid.")
        exact = {
            "pose_kind": "camera_pose_se3",
            "direction": "current_camera_to_origin_camera",
            "source_space": "camera_frame",
            "target_space": "vo_origin_frame",
            "translation_unit": "unit_step",
            "rotation_unit": "rad",
            "scale_status": "unit_step_unscaled",
            "frame_convention": (
                "current_camera_to_segment_origin_camera"
            ),
        }
        for name, expected in exact.items():
            if values[name] != expected:
                raise ValueError(
                    f"Temporal 3D pose {name} must be {expected!r}."
                )
        axes = (
            values["trajectory_x_axis"],
            values["trajectory_y_axis"],
        )
        if (
            any(axis not in {"x", "y", "z"} for axis in axes)
            or axes[0] == axes[1]
        ):
            raise ValueError(
                "Temporal 3D pose trajectory axes must be distinct x/y/z "
                "axes."
            )
        for name, normalized in values.items():
            if not normalized:
                raise ValueError(
                    f"Temporal 3D pose {name} must not be empty."
                )
            object.__setattr__(self, name, normalized)

    def to_dict(self) -> dict[str, str]:
        return {
            "path": self.path,
            "pose_kind": self.pose_kind,
            "direction": self.direction,
            "source_space": self.source_space,
            "target_space": self.target_space,
            "translation_unit": self.translation_unit,
            "rotation_unit": self.rotation_unit,
            "scale_status": self.scale_status,
            "frame_convention": self.frame_convention,
            "trajectory_x_axis": self.trajectory_x_axis,
            "trajectory_y_axis": self.trajectory_y_axis,
        }

    @classmethod
    def from_mapping(
        cls,
        value: Mapping[str, Any],
    ) -> "TemporalPose3DContract":
        if not isinstance(value, Mapping):
            raise TypeError(
                "Temporal 3D pose contract payload must be a mapping."
            )
        return cls(
            path=str(value.get("path") or ""),
            pose_kind=str(value.get("pose_kind") or ""),
            direction=str(value.get("direction") or ""),
            source_space=str(value.get("source_space") or ""),
            target_space=str(value.get("target_space") or ""),
            translation_unit=str(value.get("translation_unit") or ""),
            rotation_unit=str(value.get("rotation_unit") or ""),
            scale_status=str(value.get("scale_status") or ""),
            frame_convention=str(value.get("frame_convention") or ""),
            trajectory_x_axis=str(value.get("trajectory_x_axis") or ""),
            trajectory_y_axis=str(value.get("trajectory_y_axis") or ""),
        )


@dataclass(frozen=True, slots=True)
class TemporalOutputField:
    """One declared scalar field addressable inside an observation payload."""

    path: str
    label: str
    value_kind: TemporalValueKind
    unit: str = ""
    role: str = "value"
    plottable: bool = False
    required: bool = True

    def __post_init__(self) -> None:
        normalized_path = str(self.path or "").strip()
        if not normalized_path or any(
            not segment for segment in normalized_path.split(".")
        ):
            raise ValueError("Temporal output field path is invalid.")
        object.__setattr__(self, "path", normalized_path)
        object.__setattr__(
            self,
            "label",
            str(self.label or "").strip() or normalized_path,
        )
        if not isinstance(self.value_kind, TemporalValueKind):
            object.__setattr__(
                self,
                "value_kind",
                TemporalValueKind(str(self.value_kind)),
            )
        object.__setattr__(self, "unit", str(self.unit or "").strip())
        object.__setattr__(
            self,
            "role",
            str(self.role or "").strip() or "value",
        )
        if self.plottable and self.value_kind not in {
            TemporalValueKind.FLOAT,
            TemporalValueKind.INTEGER,
        }:
            raise ValueError("Only numeric output fields may be plottable.")

    def to_dict(self) -> dict[str, object]:
        return {
            "path": self.path,
            "label": self.label,
            "value_kind": self.value_kind.value,
            "unit": self.unit,
            "role": self.role,
            "plottable": bool(self.plottable),
            "required": bool(self.required),
        }

    @classmethod
    def from_mapping(
        cls,
        value: Mapping[str, Any],
    ) -> "TemporalOutputField":
        if not isinstance(value, Mapping):
            raise TypeError("Temporal output field payload must be a mapping.")
        return cls(
            path=str(value.get("path") or ""),
            label=str(value.get("label") or ""),
            value_kind=TemporalValueKind(
                str(value.get("value_kind") or "")
            ),
            unit=str(value.get("unit") or ""),
            role=str(value.get("role") or "value"),
            plottable=bool(value.get("plottable", False)),
            required=bool(value.get("required", True)),
        )


@dataclass(frozen=True, slots=True)
class TemporalOutputSchema:
    """Declared output alignment and supported first-party presentations."""

    output_kind: str
    schema_version: str
    alignment: TemporalOutputAlignment
    presentation_kinds: tuple[TemporalPresentationKind, ...]
    preferred_presentation: TemporalPresentationKind
    coordinate_space: str
    clock_domain: str
    fields: tuple[TemporalOutputField, ...] = ()
    trajectory_kind: str = ""
    calibration_required: bool = False
    transform_2d: TemporalTransform2DContract | None = None
    pose_3d: TemporalPose3DContract | None = None
    event: TemporalEventContract | None = None

    def __post_init__(self) -> None:
        output_kind = str(self.output_kind or "").strip()
        schema_version = str(self.schema_version or "").strip()
        coordinate_space = str(self.coordinate_space or "").strip()
        clock_domain = str(self.clock_domain or "").strip()
        if not output_kind:
            raise ValueError("output_kind must not be empty.")
        if not schema_version:
            raise ValueError("schema_version must not be empty.")
        if not coordinate_space or not clock_domain:
            raise ValueError(
                "Temporal output schema requires coordinate and clock domains."
            )
        object.__setattr__(self, "output_kind", output_kind)
        object.__setattr__(self, "schema_version", schema_version)
        object.__setattr__(self, "coordinate_space", coordinate_space)
        object.__setattr__(self, "clock_domain", clock_domain)
        if not isinstance(self.alignment, TemporalOutputAlignment):
            object.__setattr__(
                self,
                "alignment",
                TemporalOutputAlignment(str(self.alignment)),
            )
        kinds = tuple(
            item
            if isinstance(item, TemporalPresentationKind)
            else TemporalPresentationKind(str(item))
            for item in self.presentation_kinds
        )
        kinds = tuple(dict.fromkeys(kinds))
        if not kinds:
            raise ValueError(
                "Temporal output schema requires a presentation kind."
            )
        object.__setattr__(self, "presentation_kinds", kinds)
        preferred = (
            self.preferred_presentation
            if isinstance(
                self.preferred_presentation,
                TemporalPresentationKind,
            )
            else TemporalPresentationKind(str(self.preferred_presentation))
        )
        if preferred not in kinds:
            raise ValueError(
                "Preferred presentation must be one of presentation_kinds."
            )
        object.__setattr__(self, "preferred_presentation", preferred)
        fields = tuple(self.fields)
        if any(not isinstance(item, TemporalOutputField) for item in fields):
            raise TypeError("fields must contain TemporalOutputField values.")
        paths = tuple(item.path for item in fields)
        if len(paths) != len(set(paths)):
            raise ValueError("Temporal output field paths must be unique.")
        if (
            TemporalPresentationKind.PLOT in kinds
            and not any(item.plottable for item in fields)
        ):
            raise ValueError(
                "Plot-capable temporal output schema needs a plotted field."
            )
        trajectory_kind = str(self.trajectory_kind or "").strip()
        if TemporalPresentationKind.TRAJECTORY in kinds:
            if trajectory_kind not in {
                "image_2d",
                "camera_pose_2d",
                "camera_pose_plan_view",
                "projected_scene_2d",
            }:
                raise ValueError(
                    "Trajectory schema requires an explicit supported "
                    "trajectory_kind."
                )
            role_fields = {
                role: tuple(item for item in fields if item.role == role)
                for role in (
                    "trajectory_x",
                    "trajectory_y",
                    "trajectory_valid",
                    "trajectory_coordinate_space",
                    "trajectory_units",
                    "trajectory_kind",
                    "calibration_ref",
                )
            }
            for role in (
                "trajectory_x",
                "trajectory_y",
                "trajectory_valid",
                "trajectory_coordinate_space",
                "trajectory_units",
                "trajectory_kind",
            ):
                if len(role_fields[role]) != 1:
                    raise ValueError(
                        "Trajectory schema requires exactly one "
                        f"{role!r} field."
                    )
            for role in ("trajectory_x", "trajectory_y"):
                if role_fields[role][0].value_kind not in {
                    TemporalValueKind.FLOAT,
                    TemporalValueKind.INTEGER,
                }:
                    raise ValueError(
                        f"{role} must reference a numeric output field."
                    )
            x_unit = role_fields["trajectory_x"][0].unit
            y_unit = role_fields["trajectory_y"][0].unit
            if not x_unit or x_unit != y_unit:
                raise ValueError(
                    "Trajectory x/y fields require the same explicit unit."
                )
            if (
                role_fields["trajectory_valid"][0].value_kind
                is not TemporalValueKind.BOOLEAN
            ):
                raise ValueError(
                    "trajectory_valid must reference a boolean field."
                )
            for role in (
                "trajectory_coordinate_space",
                "trajectory_units",
                "trajectory_kind",
            ):
                if (
                    role_fields[role][0].value_kind
                    is not TemporalValueKind.TEXT
                ):
                    raise ValueError(
                        f"{role} must reference a text field."
                    )
            calibration_fields = role_fields["calibration_ref"]
            if self.calibration_required:
                if (
                    len(calibration_fields) != 1
                    or calibration_fields[0].value_kind
                    is not TemporalValueKind.TEXT
                ):
                    raise ValueError(
                        "Calibration-required trajectory schema needs one "
                        "text calibration_ref field."
                    )
        elif trajectory_kind or self.calibration_required:
            raise ValueError(
                "Trajectory metadata requires trajectory presentation support."
            )
        object.__setattr__(self, "trajectory_kind", trajectory_kind)
        object.__setattr__(
            self,
            "calibration_required",
            bool(self.calibration_required),
        )
        transform_2d = self.transform_2d
        if (
            transform_2d is not None
            and not isinstance(transform_2d, TemporalTransform2DContract)
        ):
            raise TypeError(
                "transform_2d must be a TemporalTransform2DContract."
            )
        if (
            transform_2d is not None
            and transform_2d.target_space != coordinate_space
        ):
            raise ValueError(
                "Temporal 2D transform target space must match the output "
                "coordinate space."
            )
        object.__setattr__(self, "transform_2d", transform_2d)
        pose_3d = self.pose_3d
        if (
            pose_3d is not None
            and not isinstance(pose_3d, TemporalPose3DContract)
        ):
            raise TypeError("pose_3d must be a TemporalPose3DContract.")
        if pose_3d is not None:
            if pose_3d.target_space != coordinate_space:
                raise ValueError(
                    "Temporal 3D pose target space must match the output "
                    "coordinate space."
                )
            if trajectory_kind != "camera_pose_plan_view":
                raise ValueError(
                    "Temporal 3D pose requires camera_pose_plan_view "
                    "trajectory kind."
                )
            if not self.calibration_required:
                raise ValueError(
                    "Temporal 3D pose requires explicit calibration."
                )
            x_fields = tuple(
                item for item in fields if item.role == "trajectory_x"
            )
            y_fields = tuple(
                item for item in fields if item.role == "trajectory_y"
            )
            if (
                len(x_fields) != 1
                or len(y_fields) != 1
                or x_fields[0].unit != pose_3d.translation_unit
                or y_fields[0].unit != pose_3d.translation_unit
            ):
                raise ValueError(
                    "Temporal 3D pose trajectory units must match pose "
                    "translation units."
                )
            scale_fields = tuple(
                item for item in fields if item.role == "scale_status"
            )
            if (
                len(scale_fields) != 1
                or scale_fields[0].value_kind is not TemporalValueKind.TEXT
            ):
                raise ValueError(
                    "Temporal 3D pose requires one text scale_status field."
                )
        object.__setattr__(self, "pose_3d", pose_3d)
        event = self.event
        if event is not None and not isinstance(
            event,
            TemporalEventContract,
        ):
            raise TypeError("event must be a TemporalEventContract.")
        if event is not None:
            if self.alignment is not TemporalOutputAlignment.SEGMENT:
                raise ValueError(
                    "Temporal event contract requires segment alignment."
                )
            if TemporalPresentationKind.TABLE not in kinds:
                raise ValueError(
                    "Temporal event contract requires table presentation."
                )
            fields_by_path = {item.path: item for item in fields}
            for path in (
                event.event_id_path,
                event.event_type_path,
                event.state_path,
            ):
                field = fields_by_path.get(path)
                if (
                    field is None
                    or field.value_kind is not TemporalValueKind.TEXT
                ):
                    raise ValueError(
                        "Temporal event contract paths must reference "
                        "declared text fields."
                    )
        elif self.alignment is TemporalOutputAlignment.SEGMENT:
            raise ValueError(
                "Segment-aligned output requires an explicit event contract."
            )
        object.__setattr__(self, "event", event)
        object.__setattr__(self, "fields", fields)

    def to_dict(self) -> dict[str, object]:
        payload = {
            "output_kind": self.output_kind,
            "schema_version": self.schema_version,
            "alignment": self.alignment.value,
            "presentation_kinds": [
                item.value for item in self.presentation_kinds
            ],
            "preferred_presentation": self.preferred_presentation.value,
            "coordinate_space": self.coordinate_space,
            "clock_domain": self.clock_domain,
            "fields": [item.to_dict() for item in self.fields],
            "trajectory_kind": self.trajectory_kind,
            "calibration_required": bool(self.calibration_required),
            "transform_2d": (
                None
                if self.transform_2d is None
                else self.transform_2d.to_dict()
            ),
            "pose_3d": (
                None if self.pose_3d is None else self.pose_3d.to_dict()
            ),
        }
        if self.event is not None:
            payload["event"] = self.event.to_dict()
        return payload

    @classmethod
    def from_mapping(
        cls,
        value: Mapping[str, Any],
    ) -> "TemporalOutputSchema":
        if not isinstance(value, Mapping):
            raise TypeError("Temporal output schema payload must be a mapping.")
        return cls(
            output_kind=str(value.get("output_kind") or ""),
            schema_version=str(value.get("schema_version") or ""),
            alignment=TemporalOutputAlignment(
                str(value.get("alignment") or "")
            ),
            presentation_kinds=tuple(
                TemporalPresentationKind(str(item))
                for item in tuple(value.get("presentation_kinds") or ())
            ),
            preferred_presentation=TemporalPresentationKind(
                str(value.get("preferred_presentation") or "")
            ),
            coordinate_space=str(value.get("coordinate_space") or ""),
            clock_domain=str(value.get("clock_domain") or ""),
            fields=tuple(
                TemporalOutputField.from_mapping(item)
                for item in tuple(value.get("fields") or ())
            ),
            trajectory_kind=str(value.get("trajectory_kind") or ""),
            calibration_required=bool(
                value.get("calibration_required", False)
            ),
            transform_2d=(
                TemporalTransform2DContract.from_mapping(
                    value["transform_2d"]
                )
                if value.get("transform_2d") is not None
                else None
            ),
            pose_3d=(
                TemporalPose3DContract.from_mapping(value["pose_3d"])
                if value.get("pose_3d") is not None
                else None
            ),
            event=(
                TemporalEventContract.from_mapping(value["event"])
                if value.get("event") is not None
                else None
            ),
        )


__all__ = [
    "TemporalOutputAlignment",
    "TemporalEventContract",
    "TemporalEventInterval",
    "TemporalOutputField",
    "TemporalOutputSchema",
    "TemporalPose3DContract",
    "TemporalPresentationKind",
    "TemporalTransform2DContract",
    "TemporalValueKind",
    "project_temporal_event_intervals",
]
