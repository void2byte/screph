"""The stand shows working code at once and survives code that does not work."""
import os
from pathlib import Path
import shutil
import subprocess
import sys

PACKAGE = Path(__file__).resolve().parents[1]

# A process and a copy of the package of its own: the stand imports every module again.
SCRIPT = '''
import sys, time
from pathlib import Path
from PySide6.QtWidgets import QApplication
app = QApplication([])
from screph_character.demos import animation_stand

stand = animation_stand.AnimationStand()
stand.show()

def until(condition, seconds=20.):
    end = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < end, stand.message.text()
        app.processEvents()
        time.sleep(.005)

def plays():
    skit = stand.stage.actor.skit
    before = skit.elapsed
    until(lambda: skit.busy and skit.elapsed != before)

plays()
code = Path("screph_character/skits/hammer.py")
good, first = code.read_text(encoding="utf-8"), stand.stage

code.write_text(good.replace("def swing(self, t):", "def swing(self, t:"), encoding="utf-8")
until(lambda: "hammer.py:" in stand.message.text())
assert stand.stage is first
plays()

code.write_text(good.replace("def nail(self, place):", "def nail(self, place):\\n        missing.name"), encoding="utf-8")
until(lambda: "NameError" in stand.message.text())
assert stand.stage is first and "hammer.py:" in stand.message.text()
plays()

code.write_text(good.replace("seconds = 7.6", "seconds = 5.5"), encoding="utf-8")
until(lambda: stand.stage is not first)
assert stand.stage.actor.skit.skit.seconds == 5.5 and "NameError" not in stand.message.text()
plays()

# A changed skit comes to the front by itself.
other = Path("screph_character/skits/net.py")
other.write_text(other.read_text(encoding="utf-8") + "# changed\\n", encoding="utf-8")
until(lambda: stand.act == "skit:net")
plays()
stand.close()
'''


def test_reload_keeps_the_last_working_version(tmp_path):
    shutil.copytree(PACKAGE, tmp_path / PACKAGE.name, ignore=shutil.ignore_patterns(
        "tests", "archive", "artifacts", "docs", "__pycache__", "*.mp3", "*.wav", "*.mp4"))
    environment = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "PYTHONPATH": str(tmp_path),
                   "PYTHONDONTWRITEBYTECODE": "1", "PYTHONIOENCODING": "utf-8"}
    result = subprocess.run([sys.executable, "-c", SCRIPT], cwd=tmp_path, env=environment, timeout=120,
                            capture_output=True, text=True, encoding="utf-8")
    assert result.returncode == 0, result.stdout + result.stderr
