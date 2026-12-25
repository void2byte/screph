"""Bounded photographed asset loading with byte integrity and honest provenance."""
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path

from PySide6.QtGui import QImage

from utils.app_paths import get_resource_file


@dataclass(frozen=True)
class PhotoAsset:
    key: str
    path: Path
    image: QImage
    provenance: dict


def load_photo(key, *, root=None):
    if key not in {"coins", "color", "document"}:
        raise ValueError("Неизвестный фотографический источник")
    root = Path(root) if root is not None else get_resource_file("application_test_lab", "fixtures", "applied_cv")
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    if manifest.get("schema") != "screph.applied-cv-photos/1":
        raise ValueError("Неизвестный manifest фотографий")
    record = dict(manifest["assets"][key])
    filename = record["file"]
    if not isinstance(filename, str) or Path(filename).name != filename or Path(filename).suffix.lower() not in {".png", ".jpg", ".jpeg"}:
        raise ValueError("Источник фотографии должен быть локальным файлом manifest")
    path = root / filename
    data = path.read_bytes()
    if len(data) != record["size_bytes"] or sha256(data).hexdigest() != record["sha256"]:
        raise ValueError("Фотография не совпадает с integrity manifest")
    if record.get("kind") not in {"photograph", "generated_photograph"}:
        raise ValueError("Демонстрация требует фотографию реальных объектов")
    if record["kind"] == "generated_photograph" and not record.get("generator"):
        raise ValueError("Не указано происхождение сгенерированной фотографии")
    if record["kind"] == "photograph" and not record.get("license"):
        raise ValueError("Не указана лицензия фотографии")
    image = QImage.fromData(data)
    if image.isNull() or (image.width(), image.height()) != (record["width"], record["height"]):
        raise ValueError("Размер или формат фотографии не совпадает с manifest")
    return PhotoAsset(key, path, image, record)
