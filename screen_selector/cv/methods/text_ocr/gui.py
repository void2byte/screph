from dataclasses import dataclass
from typing import Any, Dict

DEFAULT_OCR_BACKEND = "rapidocr_ppocrv6_small"
DEFAULT_OCR_PREPROCESS = "none"


@dataclass
class TextOCRParams:
    backend: str = DEFAULT_OCR_BACKEND
    conf_min: int = 40
    psm: int = 6
    oem: int = 3
    scale: int = 2
    preprocess: str = DEFAULT_OCR_PREPROCESS
    invert: bool = False
    dpi: int = 300
    language: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "backend": str(self.backend),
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
            backend=str(data.get("backend", DEFAULT_OCR_BACKEND)),
            conf_min=int(data.get("conf_min", 40)),
            psm=int(data.get("psm", 6)),
            oem=int(data.get("oem", 3)),
            scale=int(data.get("scale", 2)),
            preprocess=str(data.get("preprocess", DEFAULT_OCR_PREPROCESS)),
            invert=bool(data.get("invert", False)),
            dpi=int(data.get("dpi", 300)),
            language=str(data.get("language", "") or ""),
        )
