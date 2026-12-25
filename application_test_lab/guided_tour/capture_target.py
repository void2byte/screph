"""Own source window: a separate process, without ScreenCapture and test frames."""
import argparse
import json
import os
from pathlib import Path

from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QApplication, QWidget


class CaptureTarget(QWidget):
    def __init__(self, title):
        super().__init__(None, Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint)
        self.setWindowTitle(title)
        self.setFixedSize(480, 280)
        self.tick = 0
        self.animation = QTimer(self)
        self.animation.setInterval(100)
        self.animation.timeout.connect(self.advance)
        self.animation.start()

    def advance(self):
        self.tick += 1
        self.update()

    def paintEvent(self, event):
        with QPainter(self) as painter:
            painter.fillRect(self.rect(), QColor(22, 40, 58))
            # Constant color markers make it possible to check the source in a real frame.
            painter.fillRect(12, 12, 30, 30, QColor(240, 40, 180))
            painter.fillRect(438, 12, 30, 30, QColor(30, 220, 180))
            painter.setPen(Qt.GlobalColor.white)
            painter.drawText(58, 32, 'Screph: учебное окно захвата')
            painter.drawText(30, 80, f'Живое изображение · кадр {self.tick:06}')
            painter.fillRect(25 + (self.tick * 9) % 345, 125, 65, 75, QColor(240, 190, 40))
            painter.drawText(30, 248, 'Записывается только это окно. Личных данных нет.')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--title', required=True)
    parser.add_argument('--receipt', type=Path, required=True)
    parser.add_argument('--stop-file', type=Path, required=True)
    parser.add_argument('--max-lifetime-seconds', type=int, default=300)
    args = parser.parse_args(argv)
    app = QApplication([])
    widget = CaptureTarget(args.title)
    area = app.primaryScreen().availableGeometry()
    widget.move(area.left() + 30, area.top() + 50)
    widget.showMinimized()
    args.receipt.write_text(json.dumps(dict(process_id=os.getpid(), parent_process_id=os.getppid(),
        hwnd=int(widget.winId()), title=args.title, qt_platform=app.platformName())), encoding='utf-8')
    # With a venv on Windows QProcess owns the launcher PID, while the window belongs to the
    # child Python PID. Its own stop file ends the Qt event loop regardless of this difference.
    lifetime = QTimer(widget)
    lifetime.setInterval(100)
    lifetime.timeout.connect(lambda: app.quit() if args.stop_file.exists() else None)
    lifetime.start()
    # Last lifetime limit, even if the controlling process terminates abnormally.
    QTimer.singleShot(max(30, min(3600, args.max_lifetime_seconds)) * 1000, app.quit)
    return app.exec()


if __name__ == '__main__':
    raise SystemExit(main())
