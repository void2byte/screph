"""Convert the generated Screph PNG to the Windows shortcut icon."""
from pathlib import Path
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    source = ROOT / "assets/app_icon_256.png"
    if not source.is_file():
        raise SystemExit("Run scripts/create_app_icon.py first")
    with Image.open(source) as image:
        image.save(ROOT / "assets/custom_icon.ico", sizes=[(size, size) for size in (16, 24, 32, 48, 64, 128, 256)])
