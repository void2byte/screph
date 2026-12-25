"""Own deterministic pixels; neither photographs nor anyone else's data."""
from __future__ import annotations
from pathlib import Path
import cv2
import numpy as np
from .io_utils import digest, rgba_png, owned_path, write_json

SIZE = (768, 512)
SEARCH = (16, 16, 752, 496)
TEMPLATE = (236, 140, 476, 332)
FEATURE = (540, 176, 688, 312)
DATASET = (72, 356, 200, 472)
SHIFT = (160, 148)
CASES = ('original', 'shifted', 'absent')


def make_images(seed: int = 73129) -> dict[str, np.ndarray]:
    if type(seed) is not int or not 0 <= seed <= 2147483647:
        raise ValueError('Неверный seed')
    w, h = SIZE
    base = np.full((h, w, 4), (236, 240, 244, 255), dtype=np.uint8)
    cv2.rectangle(base, (18, 18), (749, 493), (122, 137, 153, 255), 2)
    cv2.rectangle(base, (554, 188), (674, 274), (63, 108, 147, 255), -1)
    cv2.rectangle(base, (562, 196), (666, 266), (189, 213, 227, 255), 3)
    cv2.rectangle(base, (83, 369), (189, 458), (137, 152, 177, 255), -1)
    for x in range(94, 179, 20):
        cv2.line(base, (x, 379), (x, 448), (218, 230, 240, 255), 5)
    # A faint low-contrast detail helps to see the meaning of thresholds, but not random annotation.
    rng = np.random.default_rng(seed)
    part = np.full((160, 208, 4), (236, 240, 244, 255), np.uint8)
    poly = np.array([(16, 0), (188, 0), (207, 19), (207, 139),
                     (188, 159), (16, 159), (0, 143), (0, 16)], np.int32)
    cv2.fillPoly(part, [poly], (42, 66, 87, 255))
    cv2.rectangle(part, (56, 26), (181, 133), (164, 194, 204, 255), -1)
    cv2.rectangle(part, (79, 50), (160, 111), (57, 87, 109, 255), -1)
    for y in (38, 121):
        cv2.circle(part, (28, y), 12, (224, 230, 231, 255), -1)
        cv2.circle(part, (28, y), 5, (42, 66, 87, 255), -1)
    marks = rng.integers(0, 5, size=4)
    for i, mark in enumerate(marks):
        cv2.line(part, (89 + i * 16, 65), (89 + i * 16, 91 + int(mark)), (225, 233, 235, 255), 3)
    result = {}
    for name, shift in (('original', (0, 0)), ('shifted', SHIFT), ('absent', None)):
        image = base.copy()
        if shift is not None:
            x, y = 252 + shift[0], 156 + shift[1]
            image[y:y + 160, x:x + 208] = part
        result[name] = image
    return result


def write_images(root: Path, seed: int) -> dict[str, dict]:
    root.mkdir(parents=True, exist_ok=True)
    manifest = {}
    for name, image in make_images(seed).items():
        path = owned_path(root, name + '.png')
        data = rgba_png(SIZE[0], SIZE[1], image.tobytes())
        with path.open('xb') as f:
            f.write(data)
        manifest[name] = {'path': path.name, 'png_sha256': digest(data),
                          'rgba_sha256': digest(image.tobytes()), 'size': list(SIZE)}
    write_json(root / 'provenance.json', {'format': 'screph.tour-fixtures.v1',
               'seed': seed, 'origin': 'Собственная синтетическая геометрия; без персональных данных',
               'cases': manifest})
    return manifest


def verify_matches(results: list[dict], *, authored_roi: list[int]) -> None:
    """The independent oracle stays in the Lab and is not passed to the search program."""
    if [r.get('case') for r in results] != list(CASES):
        raise AssertionError('Программа пропустила или переставила кадры')
    for result, shift in zip(results, ((0, 0), SHIFT, None)):
        matches = result.get('matches')
        if not isinstance(matches, list):
            raise AssertionError('Некорректный список совпадений')
        if shift is None:
            if matches:
                raise AssertionError('Ложное распознавание на кадре без детали')
        else:
            if len(matches) != 1:
                raise AssertionError('Ожидалось ровно одно совпадение')
            expected = [authored_roi[0] + shift[0], authored_roi[1] + shift[1],
                        authored_roi[2], authored_roi[3]]
            box = matches[0].get('bbox', [])
            if (len(box) != 4 or not np.all(np.isfinite(box))
                    or any(abs(float(a) - b) > 2 for a, b in zip(box, expected))):
                raise AssertionError(f'Неверная геометрия: {box}; ожидается {expected}')
