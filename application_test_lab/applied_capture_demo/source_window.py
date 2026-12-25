"""Photographic adapter of the existing owned CaptureTarget window."""
from time import monotonic
import argparse
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path

from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QApplication,QLabel

from ..guided_tour.capture_target import CaptureTarget


class PhotoCaptureTarget(CaptureTarget):
    def __init__(self,title,photo,stop_file):
        super().__init__(title)
        self.animation.stop()
        self.setFixedSize(720,480)
        self.photo_label = QLabel(self)
        self.photo_label.setObjectName("CaptureLessonPhoto")
        self.photo_label.setGeometry(self.rect())
        dpr = self.devicePixelRatioF()
        scaled = photo.scaled(round(self.width()*dpr),round(self.height()*dpr),
                              Qt.AspectRatioMode.IgnoreAspectRatio,Qt.TransformationMode.SmoothTransformation)
        pixmap = QPixmap.fromImage(scaled)
        pixmap.setDevicePixelRatio(dpr)
        self.photo_label.setPixmap(pixmap)
        self.photo_label.show()
        self.deadline = monotonic()+300
        self.lifetime = QTimer(self)
        self.lifetime.setInterval(100)
        self.lifetime.timeout.connect(lambda:self.close() if stop_file.exists() or monotonic() >= self.deadline else None)
        self.lifetime.start()

    def closeEvent(self,event):
        self.lifetime.stop()
        super().closeEvent(event)


def main(argv=None):
    """Only the owned source window; the parent Test Lab owns all capture execution."""
    parser = argparse.ArgumentParser()
    parser.add_argument("root",type=Path)
    parser.add_argument("token")
    parser.add_argument("parent_pid",type=int)
    parser.add_argument("asset_key",choices=("coins",))
    args = parser.parse_args(argv)
    if os.name != "nt" or len(args.token) != 32:
        raise RuntimeError("Учебный источник окна требует Windows и owner token")
    from ..applied_cv_demo.assets import load_photo
    from ..guided_tour.screen_capture import _write
    app = QApplication([])
    asset = load_photo(args.asset_key)
    window = PhotoCaptureTarget("Screph Capture Lesson "+args.token,asset.image,args.root/"stop")
    window.move(app.primaryScreen().availableGeometry().topLeft())
    window.showMinimized()
    api = ctypes.WinDLL("kernel32",use_last_error=True)
    api.OpenProcess.argtypes = [wintypes.DWORD,wintypes.BOOL,wintypes.DWORD]
    api.OpenProcess.restype = wintypes.HANDLE
    api.WaitForSingleObject.argtypes = [wintypes.HANDLE,wintypes.DWORD]
    api.WaitForSingleObject.restype = wintypes.DWORD
    api.CloseHandle.argtypes = [wintypes.HANDLE]
    handles = []
    try:
        for pid in {args.parent_pid,os.getppid()}:
            handle = api.OpenProcess(0x00100000,False,pid)
            if not handle:
                raise ctypes.WinError(ctypes.get_last_error())
            handles.append(handle)
        def lease():
            path = args.root/"recording.json"
            expired = path.exists() and monotonic() >= json.loads(path.read_text("utf-8"))["deadline"]
            if expired or any(api.WaitForSingleObject(handle,0) != 258 for handle in handles):
                app.quit()
        timer = QTimer(window)
        timer.setInterval(100)
        timer.timeout.connect(lease)
        timer.start()
        geometry = window.geometry()
        _write(args.root/"ready.json",dict(token=args.token,title=window.windowTitle(),
            hwnd=int(window.winId()),process_id=os.getpid(),dpr=window.devicePixelRatioF(),
            logical_geometry=list(geometry.getRect()),source_sha256=asset.provenance["sha256"]))
        return app.exec()
    finally:
        for handle in handles:
            api.CloseHandle(handle)
