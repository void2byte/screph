"""Strict batch prefix validation without inventing initial XY or removing retract."""
import math
import re
from .toolpath import parse
from .target_platform import target, export_dialect

HEADER="(BATCH OFFLINE; INITIAL XY AND TOOL APPROACH UNKNOWN)"
def validate_program(program,target_platform=None):
    dialect=export_dialect(target() if target_platform is None else target_platform)
    lines=program.splitlines()
    work_coordinates="G54 G91.1" if dialect=="linuxcnc" else "G54"
    if len(lines)<6 or lines[:3]!=[HEADER,"G21 G90 G17 G94",work_coordinates] or program.count(work_coordinates+"\n")!=1:
        raise ValueError("Неверный batch prefix")
    if not re.fullmatch(r"G0 Z[+-]?[0-9]+\.[0-9]{6}",lines[3]):raise ValueError("Первый переход обязан быть отдельным Z retract")
    z=float(lines[3][4:])
    if not math.isfinite(z):raise ValueError("Safe Z")
    match=re.fullmatch(r"G0 X([+-]?[0-9]+\.[0-9]{6}) Y([+-]?[0-9]+\.[0-9]{6}) Z([+-]?[0-9]+\.[0-9]{6})",lines[4])
    if match is None or float(match[3])!=z:raise ValueError("Первый XY обязан быть на safe Z")
    # NcStudio's qualified subset uses incremental IJ without G91.1. Do not
    # smuggle a LinuxCNC mode word through the remaining motion stream.
    if dialect=="ncstudio" and re.search(r"\bG9[01]\.1\b",program,re.I):
        raise ValueError("NcStudio требует приращения IJ без G91.1")
    return parse("\n".join(lines[1:2]+["G91.1"]+lines[4:]))
