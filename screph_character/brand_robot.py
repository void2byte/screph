"""Original geometric Screph character. No code or classes from the Qt robot."""
from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainterPath, QPen
from PySide6.QtWidgets import QGraphicsObject

from .logo_motion import LogoMotion
from .robot_jetpack import boost_exhaust_radius, paint_jetpack
from .robot_power import PowerFrame
from .robot_projection import HeadProjection, YawProjection
from .expression import EMOTIONS, ExpressionFrame
from .crt_effect import paint_crt_flare
from .action_props import paint_props

SILVER = QColor("#aeb3b7")
WHITE = QColor("#eceeef")
BRIGHT = QColor("#ffffff")
INK = QColor("#242a2f")
SCREEN = QColor("#171d22")


def point(angle, length):
    rad = math.radians(angle)
    return QPointF(math.cos(rad)*length, math.sin(rad)*length)


class BrandRobot(QGraphicsObject):
    """One retained scene item, a geometric rig, five articulated digits per hand."""
    EMOTIONS = EMOTIONS

    def __init__(self):
        super().__init__()
        self.motion = LogoMotion()
        self.time = 0.0
        self.mouth = None
        self.emotion = "friendly"
        self.expression = ExpressionFrame()
        self.angles = {}
        self.hands = {"l": "relaxed", "r": "relaxed"}
        self.holding = False
        self.hand_angles = {}
        self.arm_reach = 1.0
        self.face_tilt = 0.0
        self.body_yaw = 0.0
        self.head_yaw = 0.0
        self.head_pitch = 0.0
        self.look = QPointF()
        self.shell = SILVER
        self.thrust = 0.0
        self.boost_level = 0.0
        self.jet_vector = QPointF(0, 1)
        self.power_frame = PowerFrame()
        self.action_props = ()
        self.setAcceptDrops(True)

    def boundingRect(self):
        return self.paint_bounds()

    def paint_bounds(self, *, include_boost=True):
        """Full painted rig; an endpoint excludes the transient travelling exhaust."""
        bounds = QRectF(-155, -145, 310, 280)
        if self.action_props:
            bounds = bounds.united(QRectF(-160,-200,320,350))
        if self.arm_reach > 1.:
            reach = 60*self.arm_reach+40
            bounds = bounds.united(QRectF(-32-reach, -10-reach, 64+2*reach, 2*reach))
        if include_boost and self.boost_level:
            # Direction and yaw may change on each frame without changing the
            # exhaust's maximum radius. Include its swept area in local space.
            radius = boost_exhaust_radius(self.boost_level)
            bounds = bounds.united(QRectF(-radius, -radius, radius*2, radius*2))
        return bounds

    def set_action_props(self, props):
        props = tuple(props)
        if props == self.action_props:
            return
        if bool(props) != bool(self.action_props):
            self.prepareGeometryChange()
        self.action_props = props
        self.update()

    def set_arm_reach(self, value):
        """Extend the articulated arms for overhead carrying; default rig is 1."""
        value = max(1., float(value))
        if value != self.arm_reach:
            self.prepareGeometryChange()
            self.arm_reach = value
            self.update()

    def set_boost_level(self, value):
        value = max(0.0, min(1.0, float(value)))
        if value == self.boost_level:
            return
        self.prepareGeometryChange()
        self.boost_level = value
        self.update()

    def dragEnterEvent(self, event):
        event.setAccepted(event.mimeData().hasColor())

    def dropEvent(self, event):
        if event.mimeData().hasColor():
            self.shell = QColor(event.mimeData().colorData())
            self.update()
            event.acceptProposedAction()

    def pose(self, angles, hands=None):
        self.angles = dict(angles)
        if hands is not None:
            self.hands = dict(hands)
        self.update()

    def wrist(self, side):
        return self._arm_points(side)[2]

    @property
    def near_side(self):
        return "l" if self.body_yaw > 0 else "r"

    def _arm_points(self, side):
        projection = YawProjection(self.body_yaw, 84)
        shoulder = projection.point(-32 if side == "l" else 32, -10)
        upper = self.angles.get(side+"a", 110 if side=="l" else 70)
        lower = self.angles.get(side+"f", -20 if side=="l" else 20)
        neutral = 110 if side == "l" else 70
        elbow = shoulder + projection.limb_vector(point(upper, 32*self.arm_reach), point(neutral, 32*self.arm_reach))
        wrist = elbow + projection.limb_vector(point(upper+lower, 28*self.arm_reach), point(90, 28*self.arm_reach))
        return shoulder, elbow, wrist

    def finger_tip(self, side):
        angle = self.angles.get(side+"a", 0)+self.angles.get(side+"f", 0)
        if self.body_yaw:
            _, elbow, wrist = self._arm_points(side)
            delta = wrist - elbow
            angle = math.degrees(math.atan2(delta.y(), delta.x()))
        return self.mapToScene(self.wrist(side)+point(angle, 25))

    def _capsule(self, painter, start, end, width, color):
        painter.setPen(QPen(INK, width+2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawLine(start, end)
        painter.setPen(QPen(color, width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawLine(start, end)
        painter.setPen(QPen(QColor("#ffffff"), 1, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawLine(start+QPointF(-2,-2), end+QPointF(-2,-2))

    def _hand(self, painter, side, angle, wrist):
        angle = self.hand_angles.get(side, angle)
        painter.save()
        painter.translate(wrist)
        painter.rotate(angle)
        if side == "l":
            painter.scale(1, -1)
        gesture = self.hands.get(side, "relaxed")
        painter.setPen(QPen(INK, 1.0))
        painter.setBrush(WHITE)
        palm = QPainterPath()
        palm.moveTo(-3,-5); palm.quadTo(8,-7,11,-3)
        palm.lineTo(11,5); palm.quadTo(4,9,-3,5); palm.closeSubpath()
        painter.drawPath(palm)
        # Four fingers, each with a proximal and distal segment. The thumb is separate.
        for index, y in enumerate((-4.2, -1.0, 2.2, 5.1)):
            extended = gesture in {"open", "wave"} or (gesture=="point" and index==0) or (gesture=="peace" and index<2)
            length = (16,18,16,12)[index] if extended else 4.3
            spread = ((index-1.5)*1.2 if gesture in {"open","wave"} else 0)
            if gesture=="peace" and index<2:
                spread = -4 if index==0 else 3
            if gesture=="point" and index==0:
                y, spread, length = -1.5, 1.5, 17
            start=QPointF(8,y); mid=QPointF(8+length*.55,y+spread*.55)
            end=QPointF(8+length,y+spread)
            for a,b in ((start,mid),(mid,end)):
                painter.setPen(QPen(INK,3.8,Qt.PenStyle.SolidLine,Qt.PenCapStyle.RoundCap)); painter.drawLine(a,b)
                painter.setPen(QPen(WHITE,2.3,Qt.PenStyle.SolidLine,Qt.PenCapStyle.RoundCap)); painter.drawLine(a,b)
        thumb = (QPointF(2,-5),QPointF(6,-12),QPointF(11,-13))
        if gesture == "thumbs_up":
            thumb = (QPointF(2,-5),QPointF(3,-15),QPointF(3,-25))
        elif gesture in {"relaxed", "point", "fist"}:
            thumb = (QPointF(2,-5),QPointF(8,-7),QPointF(12,-5))
        for a,b in zip(thumb,thumb[1:]):
            painter.setPen(QPen(INK,4.8,Qt.PenStyle.SolidLine,Qt.PenCapStyle.RoundCap)); painter.drawLine(a,b)
            painter.setPen(QPen(WHITE,3.1,Qt.PenStyle.SolidLine,Qt.PenCapStyle.RoundCap)); painter.drawLine(a,b)
        painter.restore()

    def _limbs(self, painter, sides):
        projection = YawProjection(self.body_yaw, 84)
        for side in sides:
            x = -15 if side == "l" else 15
            hip=projection.point(x,39)
            angle=self.angles.get(side+"l",100 if side=="l" else 80)
            neutral=100 if side=="l" else 80
            knee=hip+projection.limb_vector(point(angle,23),point(neutral,23))
            ankle=knee+projection.limb_vector(point(angle+self.angles.get(side+"k",0),24),point(90,24))
            far = abs(self.body_yaw) > .05 and side != self.near_side
            shell = self.shell.darker(125) if far else self.shell
            white = WHITE.darker(118) if far else WHITE
            self._capsule(painter,hip,knee,11,shell)
            self._capsule(painter,knee,ankle,9,shell)
            painter.setBrush(white); painter.setPen(QPen(INK,1.2))
            # Shoes point along the direction of travel in profile. In front,
            # retain the original broad sole and exact ankle height.
            shoe_width = 25 + 3*abs(projection.sine)
            shoe_center = 2.5*projection.cosine + 6*projection.sine
            painter.drawRoundedRect(QRectF(ankle.x()+shoe_center-shoe_width/2,ankle.y()-3,shoe_width,12),5,5)
            painter.setPen(QPen(QColor("#66727c"),1))
            painter.drawLine(QPointF(ankle.x()+shoe_center-shoe_width/2+4,ankle.y()+6),
                             QPointF(ankle.x()+shoe_center+shoe_width/2-4,ankle.y()+6))
        for side in sides:
            shoulder,elbow,wrist=self._arm_points(side)
            upper=self.angles.get(side+"a",110 if side=="l" else 70)
            total=upper+self.angles.get(side+"f",-20 if side=="l" else 20)
            far = abs(self.body_yaw) > .05 and side != self.near_side
            self._capsule(painter,shoulder,elbow,10,self.shell.darker(125) if far else self.shell)
            self._capsule(painter,elbow,wrist,8,WHITE.darker(118) if far else WHITE)
            painter.setBrush(INK); painter.setPen(QPen(SILVER,1.2)); painter.drawEllipse(elbow,4,4)
            painter.setBrush(self.shell); painter.drawEllipse(shoulder,4.5,4.5)
            if self.body_yaw:
                delta=wrist-elbow
                total=math.degrees(math.atan2(delta.y(),delta.x()))
            if not self.holding:
                self._hand(painter,side,total,wrist)

    def paint_hands(self, painter):
        for side in ("l", "r"):
            _, elbow, wrist = self._arm_points(side)
            delta = wrist-elbow
            self._hand(painter, side, math.degrees(math.atan2(delta.y(), delta.x())), wrist)

    def _torso(self, painter):
        projection=YawProjection(self.body_yaw,84)
        painter.setPen(QPen(INK,1.3))
        # Physical thickness stays visible as the front turns away. The exposed
        # side changes edges when yaw changes sign; it is not an item x scale.
        gradient=QLinearGradient(-30,-24,30,45)
        gradient.setColorAt(0,self.shell.darker(150)); gradient.setColorAt(1,self.shell.darker(115))
        painter.setBrush(gradient)
        if abs(self.body_yaw)>.001:
            painter.drawPath(projection.side(25,-24,38,13))
        edge=-25 if self.body_yaw>=0 else 25
        painter.setPen(QPen(QColor("#68747e"),1.4))
        if abs(self.body_yaw)>.001:
            for y in (2,9,16):
                painter.drawLine(projection.point(edge,y,-8),projection.point(edge,y,7))
        painter.save()
        painter.setTransform(projection.plane(13),True)
        painter.setPen(QPen(INK,1.3))
        gradient=QLinearGradient(-30,-24,28,48)
        gradient.setColorAt(0,WHITE); gradient.setColorAt(.6,self.shell); gradient.setColorAt(1,QColor("#858d93"))
        painter.setBrush(gradient)
        body=QPainterPath(); body.moveTo(-22,-25)
        body.quadTo(-33,-25,-32,-12); body.lineTo(-25,32)
        body.quadTo(-24,43,-13,45); body.lineTo(13,45)
        body.quadTo(24,43,25,32); body.lineTo(32,-12)
        body.quadTo(33,-25,22,-25); body.closeSubpath()
        painter.drawPath(body)
        painter.setBrush(INK); painter.setPen(Qt.PenStyle.NoPen)
        painter.drawRoundedRect(QRectF(-20,-12,40,26),8,8)
        painter.setPen(QPen(WHITE,1.2)); painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(QRectF(-10,-5,8,8),1.5,1.5)
        painter.drawEllipse(QRectF(3,-5,8,8))
        painter.drawLine(QPointF(-1,-1),QPointF(3,-1))
        painter.setPen(QPen(QColor("#727b83"),1.3))
        painter.drawLine(QPointF(-9,27),QPointF(9,27))
        painter.drawLine(QPointF(-6,32),QPointF(6,32))
        painter.restore()
        painter.setBrush(SILVER); painter.setPen(QPen(INK,1))
        painter.drawRoundedRect(QRectF(-8,-38,16,14),4,4)
        painter.setPen(QPen(QColor("#737e86"),1))
        painter.drawLine(QPointF(-5,-31),QPointF(5,-31))

    def _eye(self, painter, index, center, diamond=False):
        motion=self.motion.node(index,self.time)
        face = self.expression
        width,height=13*motion["width"]*face.eye_scale,13*motion["height"]*face.eye_scale
        opening = max(0., min(1., face.eye_open*(1-face.blink)))
        painter.save(); painter.translate(center)
        # The clock has already produced the lid envelope. Flatten each familiar
        # outline continuously; paint never schedules or advances a blink.
        painter.scale(1., max(.035, opening))
        if diamond: painter.rotate(45)
        painter.setPen(QPen(motion["color"],2))
        painter.setBrush(QColor(236,238,239,18))
        painter.drawRoundedRect(QRectF(-width/2,-height/2,width,height),motion["radius"]*1.5,motion["radius"]*1.5)
        if diamond: painter.rotate(-45)
        painter.setOpacity(painter.opacity()*min(1., opening*4))
        painter.setBrush(BRIGHT); painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(self.look,2.2,2.5)
        painter.restore()

    def _head_transform(self, painter):
        painter.translate(0, self.expression.head_bob)
        painter.translate(0,-35)
        painter.rotate(self.face_tilt+self.expression.head_tilt)
        painter.translate(0,35)

    def head_projection(self):
        return HeadProjection(self.head_yaw+self.expression.head_yaw, pitch=self.head_pitch)

    def mouth_geometry(self):
        """Speech owns opening directly, including pause, seek and playback rate."""
        if self.mouth is not None:
            return (20+3*self.expression.smile)*self.mouth.width, 1.8+13*self.mouth.opening
        return self.expression.mouth_width, self.expression.mouth_height

    def _face(self,painter):
        painter.save(); self._head_transform(painter)
        base_opacity = painter.opacity()
        painter.setOpacity(base_opacity*self.power_frame.shell_opacity)
        yaw = max(-1., min(1., self.head_yaw+self.expression.head_yaw))
        projection=self.head_projection()
        # A monitor is a shallow box: the back and front remain distinct in
        # profile, with a shaded side and small ventilation slots.
        gradient=QLinearGradient(-55,-120,55,-35)
        gradient.setColorAt(0,QColor("#bdc3c7")); gradient.setColorAt(1,QColor("#6b7780"))
        painter.setBrush(gradient); painter.setPen(QPen(INK,1.4))
        if abs(projection.pitch)>.001:
            painter.drawPath(projection.cap(55,-118,-37,13))
        if abs(yaw)>.001:
            painter.drawPath(projection.side(55,-118,-37,13))
        edge=-55 if yaw>=0 else 55
        painter.setPen(QPen(QColor("#515d66"),2,Qt.PenStyle.SolidLine,Qt.PenCapStyle.RoundCap))
        if abs(yaw)>.001:
            for y in (-90,-83,-76):
                painter.drawLine(projection.point(edge,y,-7),projection.point(edge,y,5))
        painter.setPen(QPen(QColor("#dfe4e7"),1))
        if abs(yaw)>.001:
            painter.drawLine(projection.point(edge,-114,-9),projection.point(edge,-114,9))
        painter.setTransform(projection.plane(13),True)
        gradient=QLinearGradient(-55,-118,55,-30)
        gradient.setColorAt(0,WHITE); gradient.setColorAt(.6,SILVER); gradient.setColorAt(1,QColor("#7c868e"))
        painter.setBrush(gradient); painter.setPen(QPen(INK,1.4))
        painter.drawRoundedRect(QRectF(-55,-120,110,85),12,12)
        painter.setBrush(SCREEN); painter.setPen(QPen(QColor("#737e86"),1))
        painter.drawRoundedRect(QRectF(-50,-113,100,70),8,8)
        painter.setPen(QPen(QColor("#3b454c"),.8))
        painter.drawLine(QPointF(-40,-107),QPointF(35,-107))
        painter.setOpacity(base_opacity*self.power_frame.face_opacity)
        centers=[QPointF(-22,-87),QPointF(22,-87),QPointF(0,-72),QPointF(0,-56)]
        for i,(a,b) in enumerate(((0,1),(1,2),(2,3),(3,0))):
            painter.setPen(QPen(QColor(174,179,183,42),.6*self.motion.link(i,self.time)))
            painter.drawLine(centers[a],centers[b])
        self._eye(painter,0,centers[0]); self._eye(painter,1,centers[1],True)
        nose=self.motion.node(2,self.time)
        painter.setPen(QPen(nose["color"],1.2)); painter.setBrush(QColor("#aeb3b7"))
        painter.drawRoundedRect(QRectF(-2.5*nose["width"],-75,5*nose["width"],6*nose["height"]),1.5,1.5)
        mouth=self.motion.node(3,self.time)
        width,height=self.mouth_geometry()
        painter.setPen(QPen(mouth["color"],1.6)); painter.setBrush(QColor("#080c0f"))
        painter.drawEllipse(QRectF(-width*mouth["width"]/2,-56-height*mouth["height"]/2,width*mouth["width"],height*mouth["height"]))
        painter.save()
        speech_gate = 1. if self.mouth is None else max(0., min(1., (self.mouth.opening-.2)/.2))
        painter.setOpacity(painter.opacity()*self.expression.smile*speech_gate)
        painter.setPen(QPen(WHITE,2.3,Qt.PenStyle.SolidLine,Qt.PenCapStyle.RoundCap))
        painter.drawLine(QPointF(-7,-58),QPointF(7,-58))
        painter.restore()
        painter.save()
        painter.setOpacity(painter.opacity()*self.expression.brow_alpha)
        painter.setPen(QPen(SILVER,1.8,Qt.PenStyle.SolidLine,Qt.PenCapStyle.RoundCap))
        left, right = self.expression.brow_left_y, self.expression.brow_right_y
        painter.drawLine(QPointF(-29,left),QPointF(-15,left+self.expression.brow_left_slope))
        painter.drawLine(QPointF(15,right),QPointF(29,right+self.expression.brow_right_slope))
        painter.restore()
        painter.restore()

    def _crt_flare(self, painter):
        frame = self.power_frame
        if frame.flare_opacity <= 0 or frame.flare_width <= 0 or frame.flare_height <= 0:
            return
        painter.save()
        self._head_transform(painter)
        painter.setTransform(self.head_projection().plane(13), True)
        painter.translate(0, -78)
        paint_crt_flare(painter, frame)
        painter.restore()

    def paint(self,painter,option,widget=None):
        frame = self.power_frame
        if frame.shell_opacity > 0:
            painter.save()
            painter.setOpacity(painter.opacity()*frame.shell_opacity)
            paint_jetpack(painter, yaw=self.body_yaw, shell=self.shell,
                          thrust=self.thrust, direction=self.jet_vector, time=self.time,
                          boost=self.boost_level)
            if abs(self.body_yaw)<.05:
                self._limbs(painter,("l","r"))
                self._torso(painter)
            else:
                far_side="r" if self.near_side=="l" else "l"
                self._limbs(painter,(far_side,))
                self._torso(painter)
                self._limbs(painter,(self.near_side,))
            painter.restore()
        if frame.shell_opacity > 0 or frame.face_opacity > 0:
            self._face(painter)
        if frame.shell_opacity > 0:
            painter.save()
            painter.setOpacity(painter.opacity()*frame.shell_opacity)
            paint_props(painter, self)
            painter.restore()
        self._crt_flare(painter)
