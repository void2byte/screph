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
{helper_bootstrap}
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
    from runtime.native_payload import ABI_GUARD_SOURCE, payload_files, stage_payload
    native = payload_files('tour-detector')
    helper_bootstrap = ''
    helper_name = 'tour_detector.py'
    if native is not None:
        native_name = 'tour_detector.cpython-312-x86_64-linux-gnu.so'
        if native_name not in native:
            raise RuntimeError('Native tour detector inventory is invalid')
        helper_name = '_tour_native/' + native_name
        helper_bootstrap = (
            ABI_GUARD_SOURCE.decode('utf-8') + "import hashlib\nimport sys\n"
            f"_helper = Path(__file__).resolve().parent / {helper_name!r}\n"
            f"if hashlib.sha256(_helper.read_bytes()).hexdigest() != {digest(native[native_name])!r}:\n"
            "    raise RuntimeError('Delivered native tour dependency digest mismatch')\n"
            "sys.path.insert(0, str(Path(__file__).resolve().parent / '_tour_native'))"
        )
    helper = project / helper_name
    source = PROGRAM.format(**modules, helper_bootstrap=helper_bootstrap)
    compile(source, str(script), 'exec')
    if (script.exists() or helper.exists() or (project / '_tour_native').exists()
            or (project / 'tour_detector.py').exists() or (project / 'demo-output').exists()):
        raise FileExistsError('Учебный код или результат уже существует')
    if native is None:
        from utils.app_paths import get_resource_file
        helper_data = get_resource_file('application_test_lab', 'guided_tour', 'detector.py').read_bytes()
        with helper.open('xb') as f:
            f.write(helper_data)
    else:
        stage_payload('tour-detector', project / '_tour_native')
        helper_data = helper.read_bytes()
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
        'modules': modules, 'helper_file': helper_name, 'sha256': hashes})
    return script, 'sha256:' + hashes['entry'], {**hashes, 'helper_file': helper_name}
