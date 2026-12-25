"""Durable daily setup, separate from read-only application snapshots."""
import json
import os
import tempfile
from pathlib import Path
from PySide6 import QtCore
from .calibration import Profile
from .toolpath import parse
from .target_platform import validate_target


def location():
    return Path(QtCore.QStandardPaths.writableLocation(QtCore.QStandardPaths.AppConfigLocation))/"workflow.json"


def save(window, path=None):
    if window.source_kind is None:
        raise ValueError("Сначала настройте камеру")
    document = {
        "schema": 2, "target": validate_target(window.batch.target), "profile": window.effective_profile().to_dict(),
        "source": {"kind": window.source_kind, "value": window.source_value, "scene":window.variant},
        "program":window.source, "tool_radius_mm":window.radius.value(),
        "margin_mm":window.margin.value(), "safe_margin_mm":window.safe_margin.value(),
        "receiver":window.receiver.currentData(), "folder":str(window.folder),
    }
    target = Path(path) if path else location()
    target.parent.mkdir(parents=True,exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=".workflow-",suffix=".json",dir=target.parent)
    try:
        with os.fdopen(fd,"w",encoding="utf-8") as stream:
            json.dump(document,stream,ensure_ascii=False,allow_nan=False,indent=2)
            stream.flush(); os.fsync(stream.fileno())
        os.replace(name,target)
    finally:
        Path(name).unlink(missing_ok=True)


def restore(window, path=None):
    target=Path(path) if path else location()
    if not target.exists():return False
    if target.stat().st_size>12_000_000:raise ValueError("Oversized workflow")
    doc=json.loads(target.read_text(encoding="utf-8"))
    if set(doc)!={"schema","target","profile","source","program","tool_radius_mm","margin_mm","safe_margin_mm","receiver","folder"} or doc["schema"]!=2:
        raise ValueError("Unsupported workflow")
    platform=validate_target(doc["target"])
    profile=Profile.from_dict(doc["profile"])
    if not isinstance(doc['program'],str):raise ValueError('Invalid program')
    if doc['program'].strip():parse(doc['program'])
    source=doc["source"]
    if set(source)!={"kind","value","scene"} or source["kind"] not in ("camera","photo","video","batch_demo"):
        raise ValueError("Unsupported acquisition source")
    if source["kind"]=="batch_demo" and profile.calibration.purpose!="synthetic":raise ValueError("Demo/profile mismatch")
    if source["kind"]!="batch_demo" and profile.calibration.purpose!="physical":raise ValueError("Physical calibration required")
    if doc["receiver"] not in ("teaching","folder"):raise ValueError("Unknown receiver")
    for key,widget in [("tool_radius_mm",window.radius),("margin_mm",window.margin),("safe_margin_mm",window.safe_margin)]:
        value=doc[key]
        if not isinstance(value,(int,float)) or not widget.minimum()<=value<=widget.maximum():raise ValueError("Invalid "+key)
    window.source=doc["program"];window.source_is_demo=source["kind"]=="batch_demo";window.variant=source["scene"];window.folder=Path(doc["folder"])
    for key,widget in [("tool_radius_mm",window.radius),("margin_mm",window.margin),("safe_margin_mm",window.safe_margin)]:
        with QtCore.QSignalBlocker(widget):widget.setValue(doc[key])
    with QtCore.QSignalBlocker(window.receiver):window.receiver.setCurrentIndex(window.receiver.findData(doc["receiver"]))
    window.set_target(platform)
    window.set_input(profile,source["kind"],source["value"])
    return True
