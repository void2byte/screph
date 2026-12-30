"""Original geometric Screph character. No code or classes from the Qt robot."""
from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainterPath, QPen, QTransform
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
TEAL = QColor("#00c8b0")  # the colour of a frame on the canvas, used only for small living points
SMALL_SCALE = .16  # device pixels per rig unit: a finger is thinner than half a pixel below it


def point(angle, length):
    rad = math.radians(angle)
    return QPointF(math.cos(rad)*length, math.sin(rad)*length)


class BrandRobot(QGraphicsObject):
    """One retained scene item, a geometric rig, five articulated digits per hand."""
    EYES = (QPointF(-22, -87), QPointF(22, -87))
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
        self.from_behind = False  # the yaw then turns the back towards the viewer
        self.shown = None  # a skit may hide a part of the figure: behind an edge, in a hole
        self.flat_limbs = False  # limbs keep their screen direction whatever the yaw is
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

    def set_shown(self, outline):
        if outline is not None or self.shown is not None:
            self.shown = outline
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
        elbow = shoulder + self._limb(projection, point(upper, 32*self.arm_reach), point(neutral, 32*self.arm_reach))
        wrist = elbow + self._limb(projection, point(upper+lower, 28*self.arm_reach), point(90, 28*self.arm_reach))
        return shoulder, elbow, wrist

    def _limb(self, projection, vector, neutral):
        return vector if self.flat_limbs else projection.limb_vector(vector, neutral)

    def finger_tip(self, side):
        angle = self.angles.get(side+"a", 0)+self.angles.get(side+"f", 0)
        if self.body_yaw:
            _, elbow, wrist = self._arm_points(side)
            delta = wrist - elbow
            angle = math.degrees(math.atan2(delta.y(), delta.x()))
        return self.mapToScene(self.wrist(side)+point(angle, 25))

    def _capsule(self, painter, start, end, width, color, small=False):
        painter.setPen(QPen(INK, width+2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawLine(start, end)
        painter.setPen(QPen(color, width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawLine(start, end)
        if small:
            return
        painter.setPen(QPen(QColor("#ffffff"), 1, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawLine(start+QPointF(-2,-2), end+QPointF(-2,-2))

    def _joint(self, painter, center, radius, far=False):
        """A joint is a node of the graph and the limbs are its links."""
        painter.setPen(QPen(INK, 1.3))
        painter.setBrush(WHITE.darker(118) if far else WHITE)
        painter.drawEllipse(center, radius, radius)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(TEAL.darker(140) if far else TEAL)
        painter.drawEllipse(center, radius*.44, radius*.44)

    def _small_hand(self, painter, gesture):
        """A palm and one stroke for the gesture instead of ten finger segments."""
        strokes = [(QPointF(1, 0), QPointF(8, 0), 7)]
        if gesture in {"open", "wave"}:
            strokes.append((QPointF(8, 0), QPointF(23, 0), 7))
        elif gesture in {"point", "peace"}:
            strokes.append((QPointF(8, -1.5), QPointF(25, 0), 3 if gesture == "point" else 6))
        elif gesture == "thumbs_up":
            strokes.append((QPointF(2, -5), QPointF(3, -24), 4))
        for ink, extra in ((INK, 4), (WHITE, 0)):  # as much outline as the separate fingers have
            for start, end, width in strokes:
                painter.setPen(QPen(ink, width+extra, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                painter.drawLine(start, end)

    def _hand(self, painter, side, angle, wrist, small=False):
        angle = self.hand_angles.get(side, angle)
        painter.save()
        painter.translate(wrist)
        painter.rotate(angle)
        if side == "l":
            painter.scale(1, -1)
        gesture = self.hands.get(side, "relaxed")
        if small:
            self._small_hand(painter, gesture)
            painter.restore()
            return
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

    def _legs(self, painter, sides, small=False):
        projection = YawProjection(self.body_yaw, 84)
        for side in sides:
            x = -15 if side == "l" else 15
            hip=projection.point(x,39)
            angle=self.angles.get(side+"l",100 if side=="l" else 80)
            neutral=100 if side=="l" else 80
            knee=hip+self._limb(projection,point(angle,23),point(neutral,23))
            ankle=knee+self._limb(projection,point(angle+self.angles.get(side+"k",0),24),point(90,24))
            far = abs(self.body_yaw) > .05 and side != self.near_side
            shell = self.shell.darker(125) if far else self.shell
            white = WHITE.darker(118) if far else WHITE
            self._capsule(painter,hip,knee,11,shell,small)
            self._capsule(painter,knee,ankle,9,shell,small)
            painter.setBrush(white); painter.setPen(QPen(INK,1.2))
            # Shoes point along the direction of travel in profile. In front,
            # retain the original broad sole and exact ankle height.
            shoe_width = 25 + 3*abs(projection.sine)
            shoe_center = 2.5*projection.cosine + 6*projection.sine*(-1 if self.from_behind else 1)
            painter.drawRoundedRect(QRectF(ankle.x()+shoe_center-shoe_width/2,ankle.y()-3,shoe_width,12),5,5)
            if small:
                continue
            painter.setPen(QPen(QColor("#66727c"),1))
            painter.drawLine(QPointF(ankle.x()+shoe_center-shoe_width/2+4,ankle.y()+6),
                             QPointF(ankle.x()+shoe_center+shoe_width/2-4,ankle.y()+6))
            self._joint(painter,knee,4.2,far)

    def _arms(self, painter, sides, small=False):
        for side in sides:
            shoulder,elbow,wrist=self._arm_points(side)
            upper=self.angles.get(side+"a",110 if side=="l" else 70)
            total=upper+self.angles.get(side+"f",-20 if side=="l" else 20)
            far = abs(self.body_yaw) > .05 and side != self.near_side
            self._capsule(painter,shoulder,elbow,10,self.shell.darker(125) if far else self.shell,small)
            self._capsule(painter,elbow,wrist,8,WHITE.darker(118) if far else WHITE,small)
            if not small:
                self._joint(painter,elbow,4.6,far)
                self._joint(painter,shoulder,6.4,far)
            if self.body_yaw:
                delta=wrist-elbow
                total=math.degrees(math.atan2(delta.y(),delta.x()))
            if not self.holding:
                self._hand(painter,side,total,wrist,small)

    def paint_hands(self, painter):
        if self.shown is not None:
            painter.setClipPath(self.shown, Qt.ClipOperation.IntersectClip)
        for side in ("l", "r"):
            _, elbow, wrist = self._arm_points(side)
            delta = wrist-elbow
            self._hand(painter, side, math.degrees(math.atan2(delta.y(), delta.x())), wrist)

    def _torso(self, painter, small=False):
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
        if abs(self.body_yaw)>.001 and not small:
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
        if not self.from_behind:
            painter.setBrush(INK); painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRoundedRect(QRectF(-21,-15,42,32),8,8)
            if small:
                # The badge as one soft spot: its outlines are a tenth of a pixel wide.
                painter.setBrush(QColor(236,238,239,70)); painter.drawRect(QRectF(-10,-5,21,8))
            else:
                self._chest_graph(painter)
                painter.setPen(QPen(QColor("#727b83"),1.3))
                painter.drawLine(QPointF(-9,27),QPointF(9,27))
                painter.drawLine(QPointF(-6,32),QPointF(6,32))
        painter.restore()
        painter.setBrush(SILVER); painter.setPen(QPen(INK,1))
        painter.drawRoundedRect(QRectF(-8,-38,16,14),4,4)
        if small:
            return
        painter.setPen(QPen(QColor("#737e86"),1))
        painter.drawLine(QPointF(-5,-31),QPointF(5,-31))

    def _chest_graph(self, painter):
        """The graph he carries: one input, two methods, one result, and the data on its way."""
        source, square, diamond, result = QPointF(-14,1), QPointF(0,-7), QPointF(0,9), QPointF(14,1)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor("#7d8890"),1.2))
        links = []
        for start, end in ((source,square),(source,diamond),(square,result),(diamond,result)):
            link = QPainterPath(start)
            bend = (end.x()-start.x())*.55
            link.cubicTo(start+QPointF(bend,0), end-QPointF(bend,0), end)
            painter.drawPath(link)
            links.append(link)
        phase = self.time*.45 % 1.
        painter.setPen(Qt.PenStyle.NoPen); painter.setBrush(TEAL)
        for link in links[:2] if phase < .5 else links[2:]:
            painter.drawEllipse(link.pointAtPercent(phase*2 % 1.),1.7,1.7)
        painter.setPen(QPen(WHITE,1.3)); painter.setBrush(INK)
        painter.drawEllipse(source,2.6,2.6)
        painter.drawRoundedRect(QRectF(square.x()-3.4,square.y()-3.4,6.8,6.8),1.3,1.3)
        painter.save()
        painter.translate(diamond); painter.rotate(45)
        painter.drawRoundedRect(QRectF(-3,-3,6,6),1.,1.)
        painter.restore()
        painter.setBrush(TEAL)
        painter.drawEllipse(result,3.,3.)

    def _antenna(self, painter):
        """A link that leaves the head and ends in a node, still free to be connected."""
        projection = self.head_projection()
        root = projection.point(30,-118)
        sway = 1.6*math.sin(self.time*2.1)
        tip = root+QPointF(9+sway-5*self.face_tilt/20,-15)
        link = QPainterPath(root)
        link.cubicTo(root+QPointF(0,-9), tip+QPointF(-7,3), tip)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for color, width in ((INK,4.2),(SILVER,2.)):
            painter.setPen(QPen(color,width,Qt.PenStyle.SolidLine,Qt.PenCapStyle.RoundCap))
            painter.drawPath(link)
        self._joint(painter, tip, 4.8)

    def _ports(self, painter, projection, yaw):
        """The head is a node of the graph too: an input on one side, an output on the other."""
        for x, near in ((-55, yaw >= -.001), (55, yaw <= .001)):
            center = projection.point(x, -78)
            painter.setPen(QPen(INK,1.3))
            painter.setBrush(SILVER if near else SILVER.darker(130))
            painter.drawEllipse(center, 5.5, 8.5)

    def _head_back(self, painter):
        """The other side of the monitor."""
        painter.setPen(QPen(QColor("#5d6972"),1.2)); painter.setBrush(QColor("#98a2a9"))
        painter.drawRoundedRect(QRectF(-42,-108,84,60),7,7)
        painter.setPen(QPen(QColor("#4d5860"),2.4,Qt.PenStyle.SolidLine,Qt.PenCapStyle.RoundCap))
        for x in (-26,-16,-6,4,14,24):
            painter.drawLine(QPointF(x,-101),QPointF(x,-92))
        # The mark of the face again, as a plate: four nodes and their links.
        nodes = (QPointF(-14,-76), QPointF(14,-78), QPointF(20,-60), QPointF(-6,-56))
        painter.setPen(QPen(QColor("#e7ebed"),1.6)); painter.setBrush(QColor("#5d6972"))
        for start, end in zip(nodes, nodes[1:]+nodes[:1]):
            painter.drawLine(start,end)
        for node in nodes:
            painter.drawRoundedRect(QRectF(node.x()-4,node.y()-4,8,8),1.5,1.5)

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

    def _small_eye(self, painter, center):
        """One light spot as bright as the outline and the pupil together."""
        face = self.expression
        opening = max(.035, min(1., face.eye_open*(1-face.blink)))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(WHITE)
        painter.drawEllipse(center+self.look, 6.6*face.eye_scale, 6.6*face.eye_scale*opening)

    def _head_transform(self, painter):
        painter.translate(0, self.expression.head_bob)
        painter.translate(0,-35)
        painter.rotate(self.face_tilt+self.expression.head_tilt)
        painter.translate(0,35)

    def head_transform(self):
        """From the front plane of the head to the rig."""
        head = QTransform()
        self._head_transform(head)
        return self.head_projection().plane(13) * head

    def head_projection(self):
        return HeadProjection(self.head_yaw+self.expression.head_yaw, pitch=self.head_pitch)

    def eye_positions(self):
        """Pupil centres in scene coordinates, using the exact transforms of _face."""
        head = self.head_transform()
        return tuple(self.mapToScene(head.map(center + self.look)) for center in self.EYES)

    def mouth_geometry(self):
        """Speech owns opening directly, including pause, seek and playback rate."""
        if self.mouth is not None:
            return (20+3*self.expression.smile)*self.mouth.width, 1.8+13*self.mouth.opening
        return self.expression.mouth_width, self.expression.mouth_height

    def _face(self,painter,small=False):
        painter.save(); self._head_transform(painter)
        base_opacity = painter.opacity()
        painter.setOpacity(base_opacity*self.power_frame.shell_opacity)
        if not small:
            self._antenna(painter)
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
        if abs(yaw)>.001 and not small:
            for y in (-90,-83,-76):
                painter.drawLine(projection.point(edge,y,-7),projection.point(edge,y,5))
            painter.setPen(QPen(QColor("#dfe4e7"),1))
            painter.drawLine(projection.point(edge,-114,-9),projection.point(edge,-114,9))
        if not small:
            self._ports(painter,projection,yaw)
        painter.setTransform(projection.plane(13),True)
        gradient=QLinearGradient(-55,-118,55,-30)
        gradient.setColorAt(0,WHITE); gradient.setColorAt(.6,SILVER); gradient.setColorAt(1,QColor("#7c868e"))
        painter.setBrush(gradient); painter.setPen(QPen(INK,1.4))
        painter.drawRoundedRect(QRectF(-55,-120,110,85),12,12)
        if self.from_behind:
            self._head_back(painter)
            painter.restore()
            return
        painter.setBrush(SCREEN); painter.setPen(QPen(QColor("#737e86"),1))
        painter.drawRoundedRect(QRectF(-50,-113,100,70),8,8)
        if small:
            painter.setOpacity(base_opacity*self.power_frame.face_opacity)
            for center in self.EYES:
                self._small_eye(painter, center)
            width, height = self.mouth_geometry()
            painter.setPen(QPen(WHITE,1.6)); painter.setBrush(QColor("#080c0f"))
            painter.drawEllipse(QRectF(-width/2,-56-height/2,width,height))
            painter.restore()
            return
        # The corners of a frame: the screen is not a display, it is what he looks at.
        painter.setPen(QPen(QColor("#66727b"),1.5,Qt.PenStyle.SolidLine,Qt.PenCapStyle.RoundCap,Qt.PenJoinStyle.RoundJoin))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for x, y, right, down in ((-43,-106,1,1),(43,-106,-1,1),(43,-50,-1,-1),(-43,-50,1,-1)):
            painter.drawPolyline([QPointF(x,y+8*down),QPointF(x,y),QPointF(x+8*right,y)])
        painter.setOpacity(base_opacity*self.power_frame.face_opacity)
        centers=[*self.EYES,QPointF(0,-72),QPointF(0,-56)]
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
        if self.shown is not None:
            painter.setClipPath(self.shown, Qt.ClipOperation.IntersectClip)
        # The device transform includes the zoom and the pixel ratio of the screen.
        small = math.sqrt(abs(painter.deviceTransform().determinant())) < SMALL_SCALE
        if frame.shell_opacity > 0:
            painter.save()
            painter.setOpacity(painter.opacity()*frame.shell_opacity)
            jetpack = dict(yaw=self.body_yaw, shell=self.shell, thrust=self.thrust,
                           direction=self.jet_vector, time=self.time, boost=self.boost_level, small=small)
            turned = abs(self.body_yaw) >= .05
            far = ("r" if self.near_side == "l" else "l",) if turned else ()
            near = (self.near_side,) if turned else ("l","r")
            if self.from_behind:
                # The arms work in front of him, so his own back covers them.
                self._arms(painter,far+near,small)
                self._legs(painter,far+near,small)
                self._torso(painter,small)
                paint_jetpack(painter, behind=True, **jetpack)
            else:
                paint_jetpack(painter, **jetpack)
                self._arms(painter,far,small)
                self._legs(painter,far+near if turned else near,small)
                self._torso(painter,small)
            painter.restore()
        if frame.shell_opacity > 0 or frame.face_opacity > 0:
            self._face(painter,small)
        if frame.shell_opacity > 0:
            painter.save()
            painter.setOpacity(painter.opacity()*frame.shell_opacity)
            if not self.from_behind:
                self._arms(painter,near,small)
            paint_props(painter, self)
            painter.restore()
        self._crt_flare(painter)
