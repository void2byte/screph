"""Small orthographic rig: each front/side plane owns its yaw projection."""
from __future__ import annotations

from dataclasses import dataclass
from functools import cached_property
import math

from PySide6.QtCore import QPointF
from PySide6.QtGui import QPainterPath, QTransform


def _side_outline(top, bottom, half_depth):
    side = QPainterPath()
    side.moveTo(-half_depth+4, top)
    side.lineTo(half_depth, top)
    side.lineTo(half_depth, bottom)
    side.lineTo(-half_depth+4, bottom)
    side.quadTo(-half_depth, bottom, -half_depth, bottom-4)
    side.lineTo(-half_depth, top+4)
    side.quadTo(-half_depth, top, -half_depth+4, top)
    side.closeSubpath()
    return side


@dataclass(frozen=True)
class YawProjection:
    yaw: float
    degrees: float = 78.0

    @property
    def angle(self):
        return math.radians(max(-1.0, min(1.0, self.yaw)) * self.degrees)

    @cached_property
    def cosine(self):
        return math.cos(self.angle)

    @cached_property
    def sine(self):
        return math.sin(self.angle)

    def point(self, x, y, depth=0.0):
        return QPointF(x * self.cosine + depth * self.sine, y)

    def plane(self, depth=0.0):
        return QTransform(self.cosine, 0, 0, 1, depth * self.sine, 0)

    def side(self, half_width, top, bottom, half_depth):
        edge = -half_width if self.yaw >= 0 else half_width
        # Rounded back corners, a straight front seam. Construct the side in
        # its own (depth, height) plane before projecting its thickness.
        side = _side_outline(top, bottom, half_depth)
        return QTransform(self.sine, 0, 0, 1, edge*self.cosine, 0).map(side)

    def limb_vector(self, vector, neutral):
        # The front rig stores swing as an x offset. Treat its deviation from
        # rest as sagittal movement, so a rotated gait retains its stride.
        return QPointF(vector.x() * self.cosine
                       + (vector.x() - neutral.x()) * self.sine,
                       vector.y())


@dataclass(frozen=True)
class HeadProjection(YawProjection):
    """A shallow head pitches around its neck before turning horizontally.

    Coordinates are right/down/front. Positive pitch faces down; negative
    pitch faces up. Every shell facet and the face share this rotation.
    """

    pitch: float = 0.0
    pivot_y: float = -35.0

    @property
    def pitch_angle(self):
        return math.radians(max(-22.0, min(22.0, self.pitch)))

    def point(self, x, y, depth=0.0):
        cp, sp = math.cos(self.pitch_angle), math.sin(self.pitch_angle)
        vertical = y-self.pivot_y
        return QPointF(x*self.cosine+(depth*cp-vertical*sp)*self.sine,
                       self.pivot_y+vertical*cp+depth*sp)

    def plane(self, depth=0.0):
        cp, sp = math.cos(self.pitch_angle), math.sin(self.pitch_angle)
        return QTransform(self.cosine, 0, -sp*self.sine, cp,
                          (depth*cp+self.pivot_y*sp)*self.sine,
                          self.pivot_y*(1-cp)+depth*sp)

    def side(self, half_width, top, bottom, half_depth):
        # Reuse the rounded depth/height shell outline, then apply the same
        # pitch/yaw rotation as the front plane rather than nodding a flat image.
        edge = -half_width if self.yaw >= 0 else half_width
        outline = _side_outline(top, bottom, half_depth)
        cp, sp = math.cos(self.pitch_angle), math.sin(self.pitch_angle)
        return QTransform(cp*self.sine, sp, -sp*self.sine, cp,
                          edge*self.cosine+self.pivot_y*sp*self.sine,
                          self.pivot_y*(1-cp)).map(outline)

    def cap(self, half_width, top, bottom, half_depth):
        """Visible upper facet when looking down, lower facet when looking up."""
        edge = top if self.pitch >= 0 else bottom
        outline = QPainterPath()
        outline.addRoundedRect(-half_width, -half_depth, half_width*2, half_depth*2, 4, 4)
        cp, sp = math.cos(self.pitch_angle), math.sin(self.pitch_angle)
        return QTransform(self.cosine, 0, cp*self.sine, sp,
                          -(edge-self.pivot_y)*sp*self.sine,
                          self.pivot_y+(edge-self.pivot_y)*cp).map(outline)
