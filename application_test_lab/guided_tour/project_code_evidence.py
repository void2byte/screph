"""Project/answer evidence for the agent demo; no generated solution or oracle in prompts."""
from __future__ import annotations

import json
from pathlib import Path

import cv2

from .fixtures import CASES, SIZE, verify_matches
from .io_utils import digest


TASK = """# Поиск объекта по созданному проекту

Прочитай AGENT_INSTRUCTIONS.md, descriptor canvas_tutorial.json и его
source_project_ref, CV_METHODS.md, cv_delivery.json и контракты нужных CV-модулей.
Проект создан в отдельной демонстрации Canvas. Его описания задают область поиска и образец
детали. Посмотри изображения, сохранённые области и маски по необходимости.

Создай main.py. При обычном запуске без аргументов он должен обработать
test-images/original.png, shifted.png и absent.png в этом порядке. Используй
готовые CV-модули проекта и их настоящие ROI, порядок каналов и output bundle.
Определи метод поиска самостоятельно по образцу, без фиксированных координат
ответа, без использования имени входного файла для выбора результата. На
кадре без детали не должно быть ложного совпадения. Координаты результата —
рамка образца из проекта, перенесённая в найденное место исходного изображения,
в формате [x, y, width, height], а не tight bounding box контуров внутри образца.

Результаты сохраняй в agent-output/:
- summary.json: {"format": "screph.agent-demo-detections.v1", "results": [...]},
  где каждая строка имеет case (original/shifted/absent), matches — список
  объектов с bbox, пустой при отсутствии. Можно добавить score и диагностику.
- original-found.png, shifted-found.png, absent-found.png — исходные изображения
  того же размера с хорошо видимыми рамками совпадений и короткой надписью о
  результате. Исходные изображения не изменяй.
- original-edges.png — точная маска CV области поиска на original.png;
  template-edges.png — точная маска CV образца на original.png. Сохрани именно
  значения результата поставленных модулей, чтобы можно было сравнить с Canvas.

Используй pathlib и относительные пути от __file__. Доступны Python, numpy,
OpenCV; не устанавливай пакеты и не импортируй внутренние модули Screph.
Создай весь исходный код в новом main.py — это штатный файл, разрешённый
политикой передачи проекта. Программа при запуске пишет в agent-output/.
Не изменяй правила, исходный проект, cv_methods, CV-архивы и
изображения. Не выполняй сетевые запросы или управление мышью/клавиатурой.
Сейчас создай исходники; демонстрация запустит программу штатной кнопкой Run.
"""


def owned_file(root: Path, relative: str) -> Path:
    path = (root / relative).resolve(strict=True)
    if not path.is_relative_to(root.resolve()) or not path.is_file():
        raise AssertionError(f'Файл находится вне проекта: {relative}')
    return path


def inspect_delivery(descriptor: Path, cv_records: dict, *, native_payload: dict[str, bytes] | None = None) -> dict:
    from screen_selector.selector.persistence.project_package_reader import ProjectPackageReader
    from screen_selector.selector.persistence.project_location import resolve_project_location
    from screen_selector.cv.code_export import capture_project_subjects, generate_bundle

    location = resolve_project_location(descriptor)
    root = location.workspace_root
    package = ProjectPackageReader().read(str(descriptor))
    if not package.ok:
        raise AssertionError(f'Не читается сохранённый проект: {package.error_detail}')
    subjects = capture_project_subjects(package.payload, project_dir=package.project_dir)
    by_run = {subject.source_binding['run_id']: subject for subject in subjects}
    modules, hashes = {}, {}
    for case in ('search', 'template'):
        record = cv_records[case]
        subject = by_run.get(record['run_id'])
        if subject is None or subject.source_binding['roi'] != record['roi']:
            raise AssertionError('CV-result/ROI изменились при сохранении')
        bundle = generate_bundle(subject, native_payload=native_payload)
        if not bundle.ready:
            raise AssertionError(f'Не доставлен код CV: {bundle.issues}')
        folder = 'cv_methods/' + bundle.manifest['package_name']
        for name, content in bundle.files.items():
            relative = folder + '/' + name
            if owned_file(root, relative).read_bytes() != content:
                raise AssertionError(f'Доставленный CV-код отличается от рецепта: {relative}')
            hashes[relative] = digest(content)
        modules[case] = folder + '/pipeline.py'
    for path in (descriptor, root / 'AGENT_INSTRUCTIONS.md', root / 'CV_METHODS.md',
                 root / 'cv_delivery.json', root / 'cv_methods/__init__.py'):
        hashes[path.relative_to(root).as_posix()] = digest(path.read_bytes())
    # Protect the canonical document and every original image/mask/CV artifact.
    for path in location.source_root.rglob('*'):
        if path.is_file():
            if not path.resolve().is_relative_to(root.resolve()):
                raise AssertionError('Архив исходного проекта выходит за workspace')
            hashes[path.relative_to(root).as_posix()] = digest(path.read_bytes())
    result_manifest = owned_file(location.source_root, package.payload['cv_result_manifest_path'])
    return dict(root=root, canonical=location.canonical_path, result_manifest=result_manifest,
                modules=modules, hashes=hashes)


def prepare_code_task(delivery: dict) -> tuple[Path, dict[str, str]]:
    """Write the task beside the project; return it with digests of every agent input."""
    root, hashes = delivery['root'], dict(delivery['hashes'])
    for case in CASES:
        relative = f'test-images/{case}.png'
        hashes[relative] = digest(owned_file(root, relative).read_bytes())
    task = root / 'DEMO_TASK.md'
    # A recorded answer is bound to these bytes on every operating system.
    task.write_bytes(TASK.encode('utf-8'))
    hashes[task.name] = digest(task.read_bytes())
    return task, hashes


def verify_unchanged(root: Path, hashes: dict[str, str]) -> None:
    for relative, expected in hashes.items():
        if digest(owned_file(root, relative).read_bytes()) != expected:
            raise AssertionError(f'Агент или программа изменили исходный материал: {relative}')


def verify_outputs(root: Path, cv_records: dict) -> dict:
    output = root / 'agent-output'
    result = json.loads(owned_file(output, 'summary.json').read_text(encoding='utf-8'))
    if result.get('format') != 'screph.agent-demo-detections.v1':
        raise AssertionError('Программа не создала согласованный отчёт')
    verify_matches(result.get('results', []), authored_roi=cv_records['template']['roi'])
    output_hashes = {}
    for case in CASES:
        path = owned_file(output, case + '-found.png')
        pixels = cv2.imread(str(path), cv2.IMREAD_COLOR)
        original = cv2.imread(str(root / 'test-images' / (case + '.png')), cv2.IMREAD_COLOR)
        if pixels is None or pixels.shape[:2] != (SIZE[1], SIZE[0]):
            raise AssertionError(f'Некорректное выходное изображение: {case}')
        if original is None or (pixels == original).all():
            raise AssertionError(f'Программа не нарисовала результат: {case}')
        output_hashes[path.name] = digest(path.read_bytes())
    for case, filename in (('search', 'original-edges.png'), ('template', 'template-edges.png')):
        mask = cv2.imread(str(owned_file(output, filename)), cv2.IMREAD_GRAYSCALE)
        if mask is None or digest(mask.tobytes()) != cv_records[case]['mask_sha256']:
            raise AssertionError(f'Программа не воспроизвела маску Canvas: {case}')
    return dict(results=result['results'], output_sha256=output_hashes, exact_masks=True)
