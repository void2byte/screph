"""Short offscreen preview of the actual actor's boost and CRT relocation."""
import argparse
from dataclasses import asdict
import json
import os
from pathlib import Path

from PIL import Image
from PySide6.QtCore import QPointF
from PySide6.QtGui import QColor, QFont, QFontDatabase, QPainter
from PySide6.QtWidgets import QApplication, QWidget

from screph_character.robot_actor import RobotActor


class Stage(QWidget):
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#18252d"))
        painter.setPen(QColor("#e5edf1"))
        painter.setFont(QFont("Segoe UI", 17))
        painter.drawText(32, 42, self.tr("Скреп · форсаж и телепортация"))
        painter.setFont(QFont("Segoe UI", 11))
        painter.setPen(QColor("#a7b8c2"))
        painter.drawText(32, 70, self.tr("Перемещения укладываются во время шага демонстрации"))
        painter.end()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    options = parser.parse_args()
    options.output.mkdir(parents=True, exist_ok=True)
    app = QApplication.instance() or QApplication([])
    if app.platformName() != "offscreen":
        raise RuntimeError("Preview is offscreen only")
    font = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts/segoeui.ttf"
    if font.exists():
        QFontDatabase.addApplicationFont(str(font))
    host = Stage()
    host.resize(840, 410)
    actor = RobotActor(host, base_scale=1.65)
    host.show()
    actor.show()
    actor.timer.stop()
    actor.place(QPointF(200, 245))
    images, samples = [], []
    fps = 30
    events = {15: (QPointF(640, 245), "boost"),
              48: (QPointF(200, 245), "boost"),
              87: (QPointF(640, 245), "teleport"),
              120: (QPointF(200, 245), "teleport")}
    try:
        for index in range(156):
            if index in events:
                goal, style = events[index]
                assert actor.relocate_to(goal, seconds=.6, style=style)
            actor.advance_frame(1/fps)
            pixmap = host.grab()
            path = options.output / f"frame-{index:03}.png"
            if index in {23, 56, 93, 96, 100, 106}:
                assert pixmap.save(str(path))
            qimage = pixmap.toImage().convertToFormat(pixmap.toImage().Format.Format_RGBA8888)
            images.append(Image.frombytes("RGBA", (qimage.width(), qimage.height()), bytes(qimage.bits())))
            samples.append({"frame": index, "position": [actor.robot.x(), actor.robot.y()],
                            "phase": actor.relocation.phase, "boost": actor.robot.boost_level,
                            "power": asdict(actor.power.frame)})
        images[0].save(options.output / "relocation.gif", save_all=True, append_images=images[1:],
                       duration=round(1000/fps), loop=0, disposal=2)
        (options.output / "preview.json").write_text(json.dumps({"fps": fps, "samples": samples,
            "commands": actor.records, "native_qualification": False}, indent=2), encoding="utf-8")
    finally:
        actor.stop()
        host.close()


if __name__ == "__main__":
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    main()
