"""Materialization of an explicitly prepared consumer of production CV export."""
from __future__ import annotations
from pathlib import Path
import re
import shutil
from .io_utils import digest, write_json

PROGRAM = '''# Подготовленный автором тура пример, НЕ результат работы AI-агента.
from pathlib import Path
import json
import cv2
from {template} import run as template_run
from {search} import run as search_run
from tour_detector import locate

ROOT = Path(__file__).resolve().parent
OUT = ROOT / 'demo-output'
OUT.mkdir(exist_ok=True)
reference = cv2.imread(str(ROOT / 'tutorial-inputs' / 'original.png'), cv2.IMREAD_COLOR)
if reference is None:
    raise RuntimeError('Исходный кадр недоступен')
template_port = template_run(reference)['ports']['result:mask']
template = template_port['value']
if not cv2.imwrite(str(OUT / 'template-edges.png'), template):
    raise RuntimeError('Не удалось записать маску эталона')
results = []
for case in ('original', 'shifted', 'absent'):
    image = cv2.imread(str(ROOT / 'tutorial-inputs' / (case + '.png')), cv2.IMREAD_COLOR)
    if image is None or image.shape != reference.shape:
        raise RuntimeError('Кадр недоступен или имеет другой размер')
    port = search_run(image)['ports']['result:mask']
    matches = locate(template, port['value'], port['roi_offset'])
    if case == 'original' and not cv2.imwrite(str(OUT / 'original-edges.png'), port['value']):
        raise RuntimeError('Не удалось записать маску поиска')
    overlay = image.copy()
    for item in matches:
        x, y, w, h = item['bbox']
        cv2.rectangle(overlay, (x, y), (x+w, y+h), (30, 170, 40), 3)
    # Даже отсутствие показано явно, не только пустым списком в JSON.
    cv2.putText(overlay, 'FOUND' if matches else 'NOT FOUND', (28, 44),
                cv2.FONT_HERSHEY_SIMPLEX, 0.65, (20, 100, 20) if matches else (30, 30, 180), 2)
    if not cv2.imwrite(str(OUT / (case + '-found.png')), overlay):
        raise RuntimeError('Не удалось записать проверяемый результат')
    results.append(dict(case=case, matches=matches))
temporary = OUT / 'summary.writing'
with temporary.open('x', encoding='utf-8') as f:
    json.dump(dict(format='screph.tour-detections.v1', author='prepared-tutorial-code', results=results),
              f, ensure_ascii=False, indent=2, allow_nan=False)
temporary.replace(OUT / 'summary.json')
'''


def materialize(project: Path, modules: dict[str, str], images: Path) -> tuple[Path, str, dict]:
    if set(modules) != {'search', 'template'}:
        raise ValueError('Нужны два production CV-модуля')
    for value in modules.values():
        if not re.fullmatch(r'cv_methods\.[A-Za-z_][A-Za-z_0-9]*\.pipeline', value):
            raise ValueError('Неверное имя сгенерированного CV-модуля')
    script = project / 'tour_find_object.py'
    helper = project / 'tour_detector.py'
    source = PROGRAM.format(**modules)
    compile(source, str(script), 'exec')
    if script.exists() or helper.exists() or (project / 'demo-output').exists():
        raise FileExistsError('Учебный код или результат уже существует')
    from utils.app_paths import get_resource_file
    helper_data = get_resource_file('application_test_lab', 'guided_tour', 'detector.py').read_bytes()
    with helper.open('xb') as f:
        f.write(helper_data)
    with script.open('x', encoding='utf-8', newline='\n') as f:
        f.write(source)
    destination = project / 'tutorial-inputs'
    destination.mkdir(exist_ok=False)
    for case in ('original', 'shifted', 'absent'):
        shutil.copyfile(images / (case + '.png'), destination / (case + '.png'))
    hashes = {'entry': digest(script.read_bytes()), 'helper': digest(helper_data)}
    write_json(project / 'tour-code-provenance.json', {
        'format': 'screph.tour-prepared-code.v1', 'created_by_ai_agent': False,
        'description': 'Подготовленный учебный потребитель экспортированных масок; без целевых координат',
        'modules': modules, 'sha256': hashes})
    return script, 'sha256:' + hashes['entry'], hashes
