"""Read the actual website SVG's SMIL curves; attenuate, never freeze them."""
from __future__ import annotations

from .paths import ASSETS_ROOT
from dataclasses import dataclass
from functools import lru_cache
from types import MappingProxyType
import xml.etree.ElementTree as ET

from PySide6.QtGui import QColor

SVG = "{http://www.w3.org/2000/svg}"
SOURCE = ASSETS_ROOT / "website-logo-animated.svg"


@dataclass(frozen=True)
class Curve:
    values: tuple[str, ...]
    duration: float
    begin: float
    color: bool

    @classmethod
    def from_element(cls, element):
        values = tuple(element.attrib["values"].split(";"))
        return cls(values, float(element.get("dur", "4s").rstrip("s")),
                   float(element.get("begin", "0s").rstrip("s")), values[0].startswith("#"))

    def value(self, time):
        phase = max(0.0, time-self.begin) % self.duration / self.duration
        position = phase*(len(self.values)-1)
        index = min(len(self.values)-2, int(position))
        amount = position-index
        a, b = self.values[index:index+2]
        if self.color:
            a, b = QColor(a), QColor(b)
            return QColor(*(round(x+(y-x)*amount) for x, y in zip(a.getRgb()[:3], b.getRgb()[:3])))
        return float(a)+(float(b)-float(a))*amount


@lru_cache(maxsize=1)
def _logo_curves():
    """Share immutable asset data; each actor still owns its phase and amplitude."""
    root = ET.parse(SOURCE).getroot()
    nodes, links = [], []
    for element in root.iter():
        animations = {child.attrib["attributeName"]: Curve.from_element(child)
                      for child in element.findall(SVG+"animate")}
        if not animations:
            continue
        if element.tag == SVG+"rect":
            nodes.append(MappingProxyType(animations))
        elif element.tag == SVG+"line":
            links.append(MappingProxyType(animations))
    if len(nodes) != 4 or len(links) != 4:
        raise ValueError("The selected website logo is not the four-node animated mark")
    return tuple(nodes), tuple(links)


class LogoMotion:
    def __init__(self, *, amplitude=.18):
        self.amplitude = amplitude
        self.nodes, self.links = _logo_curves()

    def node(self, index, time):
        curves = self.nodes[index]
        scale = lambda key: 1+self.amplitude*(curves[key].value(time)-6)/6
        raw = curves["stroke"].value(time)
        base = QColor("#eceeef")
        color = QColor(*(round(a+(b-a)*self.amplitude) for a,b in zip(base.getRgb()[:3],raw.getRgb()[:3])))
        return dict(width=scale("width"), height=scale("height"),
                    radius=1+self.amplitude*(curves["rx"].value(time)-1), color=color)

    def link(self, index, time):
        curves = self.links[index]
        return 1+self.amplitude*(curves["stroke-width"].value(time)-1)

