"""Opt-in, finite observation of the settings tour's synchronous approach call.

The profile hook reads values/results of existing calls only. It never resolves
a region, creates a candidate, tests clearance or plans a route itself. No hook
remains installed during animation, recording, cleanup or JSON serialization.
"""
from dataclasses import asdict
from hashlib import sha256
import json
import os
from pathlib import Path
import sys

from PySide6.QtCore import QPoint, QPointF, QRectF
from PySide6.QtWidgets import QCheckBox, QFormLayout, QStyle, QStyleOptionButton, QWidget

from screph_character.presentation.targets import WidgetTarget
from screph_character.robot_interactions import approach_geometry as geometry
from screph_character.robot_interactions.geometry import Rect, colliding, inside
from screph_character.robot_interactions.planner import plan_route


def _qt_rect(value):
    return None if value is None else [value.x(), value.y(), value.width(), value.height()]


def _widget_geometry(actor, widget):
    """Read allocation and style areas, without resolving or changing the target.

    Style sub-elements describe the renderer's areas, not exact painted pixels.
    In particular a checkbox's full layout allocation may contain blank space.
    """
    def scene_rect(owner, rect):
        origin = actor.viewport().mapFromGlobal(owner.mapToGlobal(QPoint()))
        transform, _ = actor.viewportTransform().inverted()
        return _qt_rect(transform.mapRect(QRectF(rect).translated(QPointF(origin))))

    result = {"class": type(widget).__name__, "object_name": widget.objectName(),
              "geometry_in_parent": _qt_rect(widget.geometry()), "local_rect": _qt_rect(widget.rect()),
              "scene_rect": scene_rect(widget, widget.rect()),
              "size_hint": [widget.sizeHint().width(), widget.sizeHint().height()],
              "ancestors": []}
    if isinstance(widget, QCheckBox):
        option = QStyleOptionButton()
        widget.initStyleOption(option)
        result["checkbox"] = {"text": widget.text(), "style": widget.style().metaObject().className(),
                              "style_areas": {}}
        for name in ("SE_CheckBoxIndicator", "SE_CheckBoxContents", "SE_CheckBoxClickRect", "SE_CheckBoxFocusRect"):
            rect = widget.style().subElementRect(getattr(QStyle.SubElement, name), option, widget)
            result["checkbox"]["style_areas"][name] = {
                "local_rect": _qt_rect(rect), "scene_rect": scene_rect(widget, rect)}
    child, parent = widget, widget.parentWidget()
    while parent is not None and len(result["ancestors"]) < 6:
        entry = {"class": type(parent).__name__, "object_name": parent.objectName(),
                 "geometry_in_parent": _qt_rect(parent.geometry()),
                 "contents_rect": _qt_rect(parent.contentsRect()),
                 "scene_rect": scene_rect(parent, parent.rect())}
        # BaseTab stores its layout in an instance attribute with this name.
        layout = QWidget.layout(parent)
        if layout is not None:
            index = layout.indexOf(child)
            item = layout.itemAt(index) if index >= 0 else None
            entry["layout"] = {"class": type(layout).__name__, "geometry": _qt_rect(layout.geometry()),
                               "child_index": index, "child_item_geometry": _qt_rect(item.geometry()) if item else None}
            if isinstance(layout, QFormLayout) and index >= 0:
                row, role = layout.getWidgetPosition(child)
                entry["layout"].update(row=row, role=role.name, field_growth_policy=layout.fieldGrowthPolicy().name)
        result["ancestors"].append(entry)
        child, parent = parent, parent.parentWidget()
    return result


class ApproachObservation:
    """One request, two candidate poses; no frame or QObject references retained."""
    def __init__(self):
        self.data = {"snapshots": [], "offsets": [], "candidate_attempts": [],
                     "candidates": [], "clearance": [], "routes": [], "errors": []}
        self.codes = {
            WidgetTarget.snapshot.__code__: "snapshot",
            geometry.approach_candidates.__code__: "candidates",
            geometry._outward_offset.__code__: "offset",
            geometry._candidate.__code__: "candidate",
            geometry.final_clearance.__code__: "clearance",
            plan_route.__code__: "route",
            geometry._valid_rect.__code__: "valid_rect",
            geometry._contained.__code__: "contained",
            inside.__code__: "inside",
            colliding.__code__: "colliding",
            Rect.intersects.__code__: "intersects",
        }

    def __enter__(self):
        self.previous = sys.getprofile()
        self.enabled = self.previous is None
        if self.enabled:
            sys.setprofile(self._observe)
        else:
            self.data["errors"].append("Existing profiler preserved; observation skipped")
        return self

    def __exit__(self, *exception):
        if self.enabled:
            sys.setprofile(self.previous)

    def _observe(self, frame, event, result):
        if event not in {"call", "return"} or frame.f_code not in self.codes:
            return
        try:
            self._read(frame, event, result)
        except BaseException as error:
            # An observation must never replace the original return/exception.
            if len(self.data["errors"]) < 8:
                self.data["errors"].append(type(error).__name__ + ": " + str(error))

    def _read(self, frame, event, result):
        name, values = self.codes[frame.f_code], frame.f_locals
        if name == "candidates" and event == "call":
            self.data["input"] = {key: asdict(values[key]) for key in ("target", "body", "world", "start")}
            self.data["input"].update(avoids=[asdict(rect) for rect in values["avoids"]],
                                      scale=values["scale"], speed=values["speed"])
        elif name == "snapshot" and event == "return" and result is not None:
            self.data["snapshots"].append({
                "identity": result.identity, "available": result.available,
                "resolved_local_region": _qt_rect(values.get("local_rect")),
                "scene_rect": _qt_rect(result.rect),
                "anchor": [result.point.x(), result.point.y()] if result.point is not None else None,
            })
        elif name == "offset" and event == "return":
            self.data["offsets"].append({
                "side": values["side"], "result": result, "return_line": frame.f_lineno,
                "locals": {key: values[key] for key in ("edge", "feet_y", "intervals", "offset", "maximum", "near", "far") if key in values},
                "stage": "reachable" if result is not None else "body_clear_offset_exceeds_reach",
            })
        elif name == "candidate" and event == "return":
            self.data["candidate_attempts"].append({
                "side": values["side"], "offset": values["offset"], "created": result is not None,
                "distance": values.get("distance"), "return_line": frame.f_lineno})
            if result is not None:
                self.data["candidates"].append(asdict(result))
        elif name == "clearance":
            if event == "call":
                self.data["clearance"].append({"side": values["candidate"].side, "predicates": []})
            else:
                entry = self.data["clearance"][-1]
                entry.update(result=result, return_line=frame.f_lineno)
                entry["stage"] = self._stage(entry)
        elif name == "route" and event == "return" and result is not None:
            self.data["routes"].append({"caller": frame.f_back.f_code.co_name,
                "start": asdict(values["start"]), "result": asdict(result), "return_line": frame.f_lineno})
        elif name == "candidates" and event == "return" and result is not None:
            self.data["accepted_sides"] = [candidate.side for candidate in result]
        elif event == "return":
            parent = frame.f_back
            generator = parent if parent.f_code.co_name == "<genexpr>" else None
            owner = generator.f_back if generator is not None else parent
            if owner.f_code is not geometry.final_clearance.__code__:
                return
            entry = {"predicate": name, "return_line": frame.f_lineno}
            if name == "colliding":
                entry["result"] = [asdict(obstacle) for obstacle in result]
            else:
                entry["result"] = result
            if name == "contained":
                entry["rect"] = asdict(values["rect"])
            elif name == "intersects":
                entry.update(rect=asdict(values["self"]), other=asdict(values["other"]),
                    scope="protected" if generator is not None and "avoid" in generator.f_locals else "core_target")
            self.data["clearance"][-1]["predicates"].append(entry)

    @staticmethod
    def _stage(entry):
        if entry["result"] is True:
            return "clear"
        for check in entry["predicates"]:
            name, value = check["predicate"], check["result"]
            if name == "valid_rect" and value is False:
                return "invalid_geometry"
            if name == "inside" and value is False:
                return "body_bounds"
            if name == "colliding" and value:
                return "body_obstacle_overlap"
            if name == "contained" and value is False:
                return "envelope_bounds"
            if name == "intersects" and value is True:
                return check["scope"] + "_overlap"
        return "anchor_mismatch_or_exception"


def approach_with_diagnostic(execution, widget, *, region, avoid, target_name, travel_seconds=None):
    """Opt-in for the one authorized S0; the ordinary tour remains unchanged."""
    actor = execution.actor
    if os.environ.get("SCREPH_CHARACTER_APPROACH_DIAGNOSTIC") != "1":
        return actor.approach_and_point(widget, region=region, avoid=avoid, travel_seconds=travel_seconds)
    observation = ApproachObservation()
    try:
        observation.data["pose_before"] = {
            "position": [actor.robot.x(), actor.robot.y()], "scale": actor.character_scale,
            "angles": dict(actor.robot.angles), "body_yaw": actor.robot.body_yaw,
            "head_yaw": actor.robot.head_yaw, "thrust": actor.robot.thrust,
        }
    except BaseException as error:
        observation.data["errors"].append("Pose: " + str(error))
    with observation:
        command = actor.approach_and_point(widget, region=region, avoid=avoid, travel_seconds=travel_seconds)
    # No Qt event processing or serialization occurs inside the observed call.
    try:
        data = observation.data
        try:
            data["widget_geometry"] = _widget_geometry(actor, widget)
        except BaseException as error:
            data["errors"].append("Widget geometry: " + str(error))
        data.update(command=asdict(command), target_name=target_name,
                    instrumentation="Scoped sys.setprofile reads existing calls; no calculations repeated",
                    time=execution.clock.elapsed())
        if not command.accepted:
            name = "approach-rejected-" + str(command.command_id)
            try:
                execution._capture(name, command_id=command.command_id, diagnostic=True)
                data["rejection_screenshot"] = str(execution.output / (name + ".png"))
            except BaseException as error:
                data["errors"].append("Rejection capture: " + str(error))
        package = Path(__file__).resolve().parents[1]
        paths = ["approach.py", "robot_actor.py", "robot_interactions/approach_geometry.py",
                 "robot_interactions/geometry.py", "robot_interactions/planner.py",
                 "robot_interactions/widgets.py", "presentation/targets.py",
                 "demos/robot_scenario.py", "demos/robot_approach_diagnostic.py",
                 "demos/robot_demo_evidence.py"]
        data["source_sha256"] = {name: sha256((package / name).read_bytes()).hexdigest() for name in paths}
        (execution.output / ("approach-diagnostic-" + str(command.command_id) + ".json")).write_text(
            json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    except BaseException as error:
        execution._pointing_errors.append("Approach diagnostic: " + str(error))
    return command
