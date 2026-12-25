"""Bounded local artifact input/output without Qt and network."""
from __future__ import annotations
import hashlib
import json
from pathlib import Path
import re
import struct
import zlib


def owned_path(root: Path, relative: str) -> Path:
    if not re.fullmatch(r'[A-Za-z0-9_./-]+', relative):
        raise ValueError('Недопустимое имя артефакта')
    p = Path(relative)
    if p.is_absolute() or '..' in p.parts or not p.parts:
        raise ValueError('Путь вне workspace')
    base = root.resolve(strict=True)
    current = root
    for parent in (root, *root.parents):
        if parent.is_symlink() or getattr(parent, 'is_junction', lambda: False)():
            raise ValueError('Symlink/junction workspace запрещён')
    for part in p.parts:
        current = current / part
        if current.is_symlink() or getattr(current, 'is_junction', lambda: False)():
            raise ValueError('Symlink артефакта запрещён')
    result = current.resolve(strict=False)
    if not result.is_relative_to(base):
        raise ValueError('Путь вне workspace')
    return result


def write_json(path: Path, value: object) -> None:
    """The scenario owns the fresh output; temp and replace are in the same directory."""
    if path.is_symlink():
        raise ValueError('JSON symlink запрещён')
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + '.writing')
    data = (json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + '\n').encode('utf-8')
    if len(data) > 16_000_000:
        raise ValueError('Превышен лимит JSON-отчёта')
    created = False
    try:
        with temporary.open('xb') as f:
            created = True
            f.write(data)
            f.flush()
        temporary.replace(path)
    finally:
        if created:
            temporary.unlink(missing_ok=True)


def rgba_png(width: int, height: int, data: bytes) -> bytes:
    if not (0 < width <= 4096 and 0 < height <= 4096 and len(data) == width * height * 4):
        raise ValueError('Неверный RGBA-буфер')
    def chunk(kind: bytes, content: bytes) -> bytes:
        return struct.pack('>I', len(content)) + kind + content + struct.pack('>I', zlib.crc32(kind + content))
    stride = width * 4
    raw = b''.join(b'\x00' + data[y * stride:(y + 1) * stride] for y in range(height))
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', width, height, 8, 6, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(raw, 1)) + chunk(b'IEND', b''))


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()
