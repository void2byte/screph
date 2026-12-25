"""Deliberately restricted RS274: mm, absolute XYZ, XY plane, incremental I/J arcs.
R arcs, full circles and all unknown/modal coordinate commands fail closed.
"""
from dataclasses import dataclass
import math
import re
import numpy as np
from screph_process.messages import translate

@dataclass
class Toolpath:
    source: str
    points: list
    segments: list

    def transformed(self, pose):
        return transform(self.points, pose)

    def bounds(self, pose=None):
        p=np.asarray(self.points if pose is None else self.transformed(pose))
        return [p.min(axis=0).tolist(),p.max(axis=0).tolist()]

def transform(points, pose):
    p=np.asarray(points,float).copy()
    t=math.radians(pose.angle)
    xy=p[:,:2] @ np.array([[math.cos(t),math.sin(t)],[-math.sin(t),math.cos(t)]])
    p[:,:2]=xy+[pose.x,pose.y]
    return p.tolist()

def parse(source):
    points=[]
    segments=[]
    pos=None
    units=absolute=plane=False
    ij=False
    motion=None
    ended=False
    feed=None
    spindle=None
    for number,line in enumerate(source.splitlines(),1):
        if ended and line.strip():
            raise ValueError(translate(
                "ModeMessages",
                "Строка {number}: данные после M2/M30",
            ).format(number=number))
        # Remove parentheses before semicolon: semicolons inside comments are harmless.
        line=re.sub(r"\([^()]*\)","",line).split(";")[0].strip().upper()
        if re.search(r"[#\[\]%=:/()]",line):
            raise ValueError(translate(
                "ModeMessages",
                "Строка {number}: выражения/подпрограммы запрещены",
            ).format(number=number))
        if not line: continue
        tokens=re.findall(r"([A-Z])\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+))",line)
        rest=re.sub(r"([A-Z])\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+))","",line)
        if rest.strip() or not tokens: raise ValueError(translate(
            "ModeMessages",
            "Строка {number}: синтаксис",
        ).format(number=number))
        words={}
        gs=[]
        ms=[]
        for letter,value in tokens:
            v=float(value)
            if not math.isfinite(v): raise ValueError("Нечисловое слово")
            if letter=="N": continue
            if letter=="G": gs.append(v)
            elif letter=="M": ms.append(v)
            else:
                if letter in words: raise ValueError("Повтор слова "+letter)
                if letter not in "XYZIJFS": raise ValueError("Неподдерживаемое слово "+letter)
                words[letter]=v
        if len([g for g in gs if g in (0,1,2,3)])>1:
            raise ValueError("Конфликт движений")
        for g in gs:
            if g==21: units=True
            elif g==90: absolute=True
            elif g==17: plane=True
            elif g==91.1: ij=True
            elif g==94: pass
            elif g in (0,1,2,3): motion=int(g)
            else: raise ValueError(translate(
                "ModeMessages",
                "Строка {number}: G{g:g} не поддерживается/конфликт системы координат",
            ).format(number=number, g=g))
        if any(m not in (2,3,5,8,9,30) for m in ms): raise ValueError("Неподдерживаемая M-команда")
        if any(m in (2,30) for m in ms):
            if any(k in words for k in "XYZIJ"): raise ValueError("M2/M30 отдельно от движения")
            ended=True
        if "F" in words and words["F"]<=0: raise ValueError("Подача >0")
        if "S" in words and words["S"]<0: raise ValueError("Обороты >=0")
        if "F" in words: feed=words["F"]
        if "S" in words: spindle=words["S"]
        if 3 in ms and (spindle is None or spindle<=0): raise ValueError("M3 требует явно заданных S>0")
        if not any(k in words for k in "XYZIJ"): continue
        if not (units and absolute and plane): raise ValueError("До движения нужны G21 G90 G17")
        if motion is None: raise ValueError("Не указан режим движения")
        if pos is None:
            if motion!=0 or not all(k in words for k in "XYZ") or any(k in words for k in "IJ"):
                raise ValueError("Первое движение: G0 с X Y Z; начальная позиция неизвестна")
            pos=[words[k] for k in "XYZ"]
            points.append(pos.copy())
            continue
        if motion in (1,2,3) and feed is None:
            raise ValueError("До рабочего движения нужна явная F (мм/мин)")
        target=[words.get(k,pos[i]) for i,k in enumerate("XYZ")]
        if motion in (0,1):
            if any(k in words for k in "IJ"): raise ValueError("I/J вне дуги")
            segments.append({"kind":motion,"start":pos.copy(),"end":target.copy()})
            points.append(target.copy())
        else:
            if not ij or not all(k in words for k in "IJ"):
                raise ValueError("Дуги: только G91.1 и оба I,J; R запрещён")
            if target[2]!=pos[2]: raise ValueError("Винтовые дуги не поддерживаются")
            center=np.array(pos[:2])+[words["I"],words["J"]]
            r=float(np.linalg.norm(np.array(pos[:2])-center))
            r2=float(np.linalg.norm(np.array(target[:2])-center))
            if r<0.001 or abs(r-r2)>0.01 or np.linalg.norm(np.array(target[:2])-pos[:2])<0.001:
                raise ValueError("Радиусы дуги/полный круг: разбейте на две дуги")
            a=math.atan2(pos[1]-center[1],pos[0]-center[0])
            b=math.atan2(target[1]-center[1],target[0]-center[0])
            sweep=(b-a)%(2*math.pi) if motion==3 else -((a-b)%(2*math.pi))
            # Sagitta <=0.02 mm, also <=1 degree.
            step=min(math.radians(1),2*math.acos(max(-1,1-min(0.02/r,1))))
            n=max(2,math.ceil(abs(sweep)/max(step,1e-6)))
            if n>100000: raise ValueError("Слишком большая дуга")
            for t in np.linspace(a,a+sweep,n+1)[1:]:
                points.append([center[0]+r*math.cos(t),center[1]+r*math.sin(t),pos[2]])
            points[-1]=target.copy()
            segments.append({"kind":motion,"start":pos.copy(),"end":target.copy(),"center":center.tolist()})
        pos=target
        if len(points)>1000000: raise ValueError("Слишком большая программа")
    if len(points)<2: raise ValueError("Нет траектории")
    return Toolpath(source,points,segments)

def collisions(points, boxes, clearance=0):
    # Exact segment-AABB clipping for sampled paths; 0.02 arc sagitta included.
    hits=[]
    p=np.asarray(points)
    for index,box in enumerate(boxes):
        lo=np.array(box[:2])-clearance-0.02
        hi=np.array(box[2:])+clearance+0.02
        for a,b in zip(p[:-1,:2],p[1:,:2]):
            lower,upper=0.,1.
            for axis in (0,1):
                delta=b[axis]-a[axis]
                if abs(delta)<1e-12:
                    if not lo[axis]<=a[axis]<=hi[axis]:
                        lower,upper=1.,0.
                        break
                else:
                    t1=(lo[axis]-a[axis])/delta
                    t2=(hi[axis]-a[axis])/delta
                    lower=max(lower,min(t1,t2))
                    upper=min(upper,max(t1,t2))
            if lower<=upper:
                hits.append(index)
                break
    return hits

def validate_placement(path, pose, profile, tool_radius=0):
    if not math.isfinite(tool_radius) or tool_radius<0: raise ValueError("Радиус инструмента >=0")
    points=path.transformed(pose)
    if collisions(points,profile.exclusions_mm,tool_radius):
        raise ValueError("Траектория пересекает прижим/исключённую зону (учтите также державку)")
    # Require every trajectory point inside the fitted blank as well as table.
    t=math.radians(pose.angle)
    corners=np.asarray(pose.corners)
    u=np.array([math.cos(t),math.sin(t)])
    v=np.array([-math.sin(t),math.cos(t)])
    c=corners.mean(axis=0)
    local=(np.asarray(points)[:,:2]-c) @ np.stack([u,v],axis=1)
    if np.any(np.abs(local[:,0])+tool_radius+0.02>pose.length/2) or np.any(np.abs(local[:,1])+tool_radius+0.02>pose.width/2):
        raise ValueError("Траектория/радиус выходит за заготовку")
    x,y,X,Y=profile.table_mm
    a=np.asarray(points)[:,:2]
    if np.any(a<[x+tool_radius,y+tool_radius]) or np.any(a>[X-tool_radius,Y-tool_radius]):
        raise ValueError("Траектория вне рабочего стола")
    return points

def export_program(path, pose, dialect, z_offset_mm, confirmed=False):
    if not confirmed: raise ValueError("Требуется явное подтверждение Z и ориентации")
    if not math.isfinite(z_offset_mm): raise ValueError("Z должен быть задан оператором")
    if dialect in ("ncstudio","linuxcnc"):
        from .ncstudio import export_nc
        output=export_nc(path,pose,z_offset_mm,confirmed)
        if dialect=="linuxcnc":
            # Both local placement (already in path) and blank pose are baked once.
            # G54 remains operator-owned; NEVER emit a second G10/G68 rotation.
            output=output.replace("NCSTUDIO OFFLINE", "LINUXCNC OFFLINE BAKED XYZ")
            output=output.replace("G54\n", "G54 G91.1\n")
        return output
    # Re-parse even when caller provides a constructed Toolpath.
    parse(path.source)
    header="(OFFLINE EXPORT - VERIFY IN CONTROLLER PREVIEW; NOT A MACHINE SAFETY SYSTEM)\nG21 G90 G17 G94\n"
    if dialect=="mach3":
        setup=f"G69\nG10 L2 P1 X{pose.x:.6f} Y{pose.y:.6f} Z{z_offset_mm:.6f}\nG54\nG68 X0 Y0 R{pose.angle:.6f}\n"
        cleanup="G69\n"
    else: raise ValueError("Неизвестный контроллер")
    # Original remains immutable. Strip end commands only from exported body to allow cleanup.
    lines=[]
    for line in path.source.splitlines():
        code=re.sub(r"\([^()]*\)","",line).split(";")[0].strip()
        tokens=re.findall(r"(?i)([A-Z])\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+))",code)
        ends=[v for letter,v in tokens if letter.upper()=="M" and float(v) in (2,30)]
        if ends:
            if len(ends)!=1 or any(letter.upper() not in ("N","M") for letter,v in tokens) or sum(letter.upper()=="M" for letter,v in tokens)!=1:
                raise ValueError("M2/M30 должен быть отдельной строкой для экспорта")
            continue
        lines.append(line)
    return header+setup+"\n".join(lines)+"\nM5\nM9\n"+cleanup+"M2\n"
