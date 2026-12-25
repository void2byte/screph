"""Offline NCStudio adapter: explicit coordinates, no G68/G10; G54 is operator-owned."""
import re
import math
from .toolpath import parse, transform

TOKEN=re.compile(r"([A-Z])\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+))",re.I)

def normalize(source):
    """Normalize units/distance/arc-center modes; strict parser validates every remaining word."""
    scale=1.; absolute=None; center_absolute=False; pos=None
    lines=[]
    for raw in source.splitlines():
        code=re.sub(r"\([^()]*\)","",raw).split(";")[0].strip().upper()
        if not code or code=="%":continue
        tokens=TOKEN.findall(code)
        if TOKEN.sub("",code).strip():raise ValueError("Выражения/неизвестный синтаксис NC")
        gs=[float(v) for k,v in tokens if k=="G"]
        for group in [(20,21),(90,91),(90.1,91.1)]:
            if sum(g in group for g in gs)>1:raise ValueError("Конфликт модальности")
        if 20 in gs:scale=25.4
        if 21 in gs:scale=1.
        if 90 in gs:absolute=True
        if 91 in gs:absolute=False
        if 90.1 in gs:center_absolute=True
        if 91.1 in gs:center_absolute=False
        values={k:float(v) for k,v in tokens if k not in ("G","M","N")}
        if any(k in values for k in "XYZ"):
            if absolute is None:raise ValueError("Укажите G90/G91")
            if pos is None and (not absolute or not all(k in values for k in "XYZ")):
                raise ValueError("Первый подвод только абсолютный XYZ")
        out=[]; target=list(pos) if pos is not None else [0.,0.,0.]
        for k,v in tokens:
            n=float(v)
            if k=="G" and n in (20,21):out.append("G21");continue
            if k=="G" and n in (90,91):out.append("G90");continue
            if k=="G" and n in (90.1,91.1):out.append("G91.1");continue
            if k in "XYZ":
                i="XYZ".index(k); n=n*scale+(pos[i] if not absolute and pos else 0)
                target[i]=n
            elif k in "IJ":
                i="IJ".index(k)
                if pos is None:raise ValueError("Центр до начальной позиции")
                n=n*scale-(pos[i] if center_absolute else 0)
            elif k=="F":n*=scale
            out.append(f"{k}{n:.9f}" if k in "XYZIJF" else k+v)
        if any(k in values for k in "XYZ"):pos=target
        lines.append(" ".join(out))
    text="\n".join(lines)+"\n"
    parse(text) # unknown commands, duplicates, unsupported arcs, offsets all fail closed
    return text

def parse_nc(source):
    result=parse(normalize(source))
    result.source=source
    return result

def export_nc(path,pose,z_offset_mm,confirmed=False):
    if not confirmed or not math.isfinite(z_offset_mm):raise ValueError("Подтвердите Z/ориентацию")
    source=normalize(path.source)
    lines=["(NCSTUDIO OFFLINE: SET G54 XY ZERO AT CALIBRATION MACHINE ORIGIN; NO ROTATION)",
           "(Z OFFSET IS EXPLICIT IN FILE; G54 Z MUST MATCH CALIBRATION Z ORIGIN)",
           "G21 G90 G17 G94", "G54"]
    pos=None; mode=None
    t=math.radians(pose.angle); co,si=math.cos(t),math.sin(t)
    for raw in source.splitlines():
        tokens=TOKEN.findall(raw)
        words={k:float(v) for k,v in tokens if k not in ("G","M","N")}
        for k,v in tokens:
            if k=="G" and float(v) in (0,1,2,3):mode=int(float(v))
        if any(k in words for k in "XYZIJ"):
            end=[words.get(k,pos[i] if pos else 0.) for i,k in enumerate("XYZ")]
            p=transform([end],pose)[0];p[2]+=z_offset_mm
            line=f"G{mode} X{p[0]:.6f} Y{p[1]:.6f} Z{p[2]:.6f}"
            if mode in (2,3):
                i,j=words["I"],words["J"]
                line+=f" I{i*co-j*si:.6f} J{i*si+j*co:.6f}"
            extras=[k+v for k,v in tokens if k in ("F","S","M")]
            lines.append(line+(" "+" ".join(extras) if extras else ""))
            pos=end
        else:
            # G91.1 intentionally not emitted: adapter requires incremental IJ dialect.
            rest=[k+v for k,v in tokens if k not in ("N","G") or k=="G" and float(v) not in (21,90,17,94,91.1)]
            if rest:lines.append(" ".join(rest))
    output="\n".join(lines)+"\n"
    # Independently reparse emitted motion stream, excluding the operator-owned G54.
    checked=parse(output.replace("G54\n","G91.1\n"))
    expected=path.transformed(pose)
    # Compare endpoints and arc centers indirectly via full sampled polyline.
    import numpy as np
    expected=np.asarray(expected);expected[:,2]+=z_offset_mm
    # Verify analytic geometry; rounded arcs can have one different subdivision.
    if len(checked.segments)!=len(path.segments) or not np.allclose(checked.points[0],expected[0],atol=.000002):
        raise ValueError("Экспорт: число сегментов/начало")
    for original,actual in zip(path.segments,checked.segments):
        if original["kind"]!=actual["kind"]:raise ValueError("Экспорт: тип движения")
        for key in ("start","end"):
            point=transform([original[key]],pose)[0];point[2]+=z_offset_mm
            if not np.allclose(point,actual[key],atol=.000002,rtol=0):raise ValueError("Экспорт: координаты")
        if "center" in original:
            point=transform([[*original["center"],0]],pose)[0][:2]
            if not np.allclose(point,actual["center"],atol=.000003,rtol=0):raise ValueError("Экспорт: центр дуги")
    return output
