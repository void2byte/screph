from dataclasses import dataclass
from typing import Any, Dict


@dataclass
class TextOCRParams:
    conf_min: int = 40
    psm: int = 6
    oem: int = 3
    scale: int = 2
    preprocess: str = "otsu"
    invert: bool = False
    dpi: int = 300
    language: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "conf_min": int(self.conf_min),
            "psm": int(self.psm),
            "oem": int(self.oem),
            "scale": int(self.scale),
            "preprocess": str(self.preprocess),
            "invert": bool(self.invert),
            "dpi": int(self.dpi),
            "language": str(self.language or ""),
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "TextOCRParams":
        return cls(
            conf_min=int(data.get("conf_min", 40)),
            psm=int(data.get("psm", 6)),
            oem=int(data.get("oem", 3)),
            scale=int(data.get("scale", 2)),
            preprocess=str(data.get("preprocess", "otsu")),
            invert=bool(data.get("invert", False)),
            dpi=int(data.get("dpi", 300)),
            language=str(data.get("language", "") or ""),
        )
