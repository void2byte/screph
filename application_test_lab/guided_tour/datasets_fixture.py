"""Four own PNGs and one exact duplicate; no models or personal data."""
from pathlib import Path

from .io_utils import digest, rgba_png, write_json

NAMES = ('square-a.png', 'square-b.png', 'circle-a.png', 'circle-b.png')


def prepare(root: Path, seed: int) -> dict:
    if type(seed) is not int or not 0 <= seed <= 2147483647:
        raise ValueError('Недопустимый seed')
    root.mkdir(parents=True, exist_ok=False)
    result = {}
    for i, name in enumerate(NAMES):
        width, height = 192, 144
        cx, cy = 84 + i * 5 + seed % 7, 70
        pixels = bytearray()
        for y in range(height):
            for x in range(width):
                inside = (abs(x-cx) <= 30 and abs(y-cy) <= 30) if i < 2 else ((x-cx)**2 + (y-cy)**2 <= 30**2)
                pixels.extend((35 + i*17, 85, 125, 255) if inside else (240, 240, 240, 255))
        path = root / ('files' if i < 2 else 'folder/Круг') / name
        path.parent.mkdir(parents=True, exist_ok=True)
        data = rgba_png(width, height, bytes(pixels))
        with path.open('xb') as stream:
            stream.write(data)
        result[name] = {'relative_path': path.relative_to(root).as_posix(), 'sha256': digest(data)}
    duplicate = root / 'folder/duplicate.png'
    with duplicate.open('xb') as stream:
        stream.write((root / result[NAMES[0]]['relative_path']).read_bytes())
    write_json(root / 'manifest.json', {'format': 'screph.datasets-fixture.v1', 'seed': seed,
                                      'images': result, 'duplicate_of': NAMES[0]})
    return result