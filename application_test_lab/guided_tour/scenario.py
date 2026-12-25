"""Versioned texts, chapter selection and plan generation; without Qt and network."""
from __future__ import annotations
import json
import re
from pathlib import Path
from typing import Any
from utils.app_paths import get_resource_file

BASE_SHA = '17a4438d8497caa1113ce585daeadd74d6b78f9d'
ACTIONS = frozenset(('orient', 'import_images', 'draw_search', 'draw_template',
                    'draw_feature',
                    'relation', 'search_cv', 'template_cv', 'cv_modes', 'dataset',
                    'save_project', 'prepare_program', 'run_program', 'show_results', 'canvas_project_panel',
                    'recap', 'blocked', 'datasets_panel', 'cv_method_panel', 'capture_codex', 'screen_capture_panel', 'video_import_panel', 'cv_pipeline_panel', 'processing_panel', 'project_code_panel'))

def load(path: Path | None = None, *, chapter: str = 'all') -> dict[str, Any]:
    if path is None and chapter == 'processing_panel':
        from .processing_panel_story import document
        result = document()
        validate(result)
        return result
    if path is None and chapter == 'project_code':
        from .project_code_story import document
        result = document()
        validate(result)
        return result
    if path is None and chapter == 'canvas_project':
        from .canvas_project_story import document
        result = document()
        validate(result)
        return result
    if path is None and chapter == 'cv_pipeline':
        from .cv_pipeline_story import document
        result = document()
        validate(result)
        return result
    if path is None and chapter == 'video_import':
        from .video_import_story import document
        result = document()
        validate(result)
        return result
    if path is None and chapter == 'screen_capture':
        from .screen_capture_story import document
        result = document()
        validate(result)
        return result
    if path is None and chapter == 'screen_capture_codex':
        from .screen_capture_codex_story import document
        result = document()
        validate(result)
        return result
    if path is None and chapter == 'cv_methods':
        from .cv_methods_story import document
        result = document()
        validate(result)
        return result
    if path is None and chapter == 'datasets':
        from .datasets_story import document
        result = document()
        validate(result)
        return result
    path = path or get_resource_file('application_test_lab', 'guided_tour', 'scenario.ru.json')
    if path.is_symlink() or path.stat().st_size > 1_000_000:
        raise ValueError('Недопустимый файл сценария')
    document = json.loads(path.read_text(encoding='utf-8'))
    validate(document)
    return document

def validate(d: dict[str, Any]) -> None:
    if d.get('format') != 'screph.guided-tour.v1' or d.get('locale') != 'ru_RU':
        raise ValueError('Неизвестный формат или локаль сценария')
    if not re.fullmatch(r'[0-9a-f]{40}', d.get('base_sha', '')):
        raise ValueError('Требуется точный базовый commit')
    chapters = {x['id'] for x in d['chapters']}
    seen: set[str] = set()
    names: set[str] = set()
    for s in d['steps']:
        if not re.fullmatch(r'GT-\d{3}', s['id']) or s['id'] in seen:
            raise ValueError('Повторный или недопустимый ID')
        if s['chapter'] not in chapters or s['action'] not in ACTIONS:
            raise ValueError('Неизвестная глава или действие')
        if not set(s['requires_steps']) <= seen:
            raise ValueError('Зависимость должна предшествовать шагу; циклы запрещены')
        if s['action'] == 'blocked':
            if s['gate'] not in d['gates'] or s['website_s']:
                raise ValueError('Блокированный шаг не может быть монтажным успехом')
        elif s['gate'] is not None:
            raise ValueError('Gate допускается только у blocked')
        for key in ('duration_s', 'website_s'):
            if type(s[key]) is not int or not 0 <= s[key] <= 300:
                raise ValueError('Недопустимая длительность')
        for key in ('title', 'narration', 'expected', 'dependency', 'success_on_screen'):
            if not isinstance(s[key], str) or not s[key].strip():
                raise ValueError(f'Отсутствует текст {key}')
        if not isinstance(s['on_screen'], str):
            raise ValueError('Текст on_screen должен быть строкой')
        phase = s.get("narration_phase", "during_action")
        if phase not in {"during_action", "after_action"}:
            raise ValueError("Неизвестный момент начала озвучки")
        if s["gate"] and phase == "after_action":
            raise ValueError("Неподключённый шаг не может озвучивать выполненное действие")
        if s['website_s'] and not str(s.get('website_narration', '')).strip():
            raise ValueError('У website-шага отсутствует отдельная озвучка')
        name = s['screenshot']['name']
        if not re.fullmatch(r'[a-z0-9-]+\.png', name) or name in names:
            raise ValueError('Недопустимое/повторное имя кадра')
        if not s['actions'] or not s['checks'] or not s['sources']:
            raise ValueError('Шаг без действий, проверок или источников')
        names.add(name)
        seen.add(s['id'])
    if set(d['presets']) != {'full', 'website', 'chapter', 'screenshots'}:
        raise ValueError('Неверный набор пресетов')

def select(d: dict[str, Any], preset: str, chapter: str = 'all',
           scope: str = 'complete') -> tuple[list[dict[str, Any]], set[str]]:
    """Returns the execution in text order and the IDs of the recorded part.

    Transitive preparation remains real but does not get into the chapter edit.
    scope=connected is an explicit coverage limitation, not the "full product".
    """
    if preset not in d['presets'] or scope not in {'complete', 'connected'}:
        raise ValueError('Неизвестный пресет/область покрытия')
    if chapter != 'all' and chapter not in {x['id'] for x in d['chapters']}:
        raise ValueError('Неизвестная глава')
    if preset == 'chapter' and chapter == 'all':
        raise ValueError('Для chapter требуется конкретная глава')
    picked = [s for s in d['steps']
              if (preset != 'website' or s['website_s'] > 0)
              and (chapter == 'all' or s['chapter'] == chapter)
              and (scope != 'connected' or not s['gate'])]
    visible = {s['id'] for s in picked}
    needed = set(visible)
    by_id = {s['id']: s for s in d['steps']}
    pending = list(needed)
    while pending:
        for dep in by_id[pending.pop()]['requires_steps']:
            if dep not in needed:
                needed.add(dep)
                pending.append(dep)
    return [s for s in d['steps'] if s['id'] in needed], visible

def render_plan(d: dict[str, Any]) -> str:
    full = sum(s['duration_s'] for s in d['steps'])
    core = sum(s['duration_s'] for s in d['steps'] if not s['gate'])
    web = sum(s['website_s'] for s in d['steps'])
    lines = ['# План воспроизводимой демонстрации Screph', '',
             '> Сгенерировано из `application_test_lab/guided_tour/scenario.ru.json`. '
             'Редактировать тексты в JSON, затем повторить генерацию.', '',
             f"База исследования: `{d['base_sha']}`; язык: `{d['locale']}`; версия сценария: `{d['version']}`.", '',
             '## Учебная задача', '',
             'Новичок обводит условную деталь, задаёт область поиска, видит роль признака и связи, '
             'применяет Canny, добавляет образец в датасет и сохраняет проект. '
             'Подготовленная учебная программа использует поставленные модули обработки: находит деталь '
             'на исходном и сдвинутом кадрах и не находит её на кадре без детали. Это **не генерация ИИ** '
             'и **не обучение модели**. Положительный результат проверяется отдельно от запуска программы.', '',
             f'Полный редакционный план: **{full//60}:{full%60:02}**. Подключённая часть: '
             f'**{core//60}:{core%60:02}**. Короткий монтаж: **{web} секунд**. '
             'Эти числа — минимальные монтажные ориентиры, не измеренный runtime. Ожидания реальных операций '
             'могут увеличить длительность; превышение 90 секунд в website отражается в отчёте, не скрывается ускорением.', '',
             '## Архитектура и границы', '',
             'Единственный управляющий контур — существующий Application Test Lab: `RunPlan` → '
             '`TestLabController` → управляемый `main.py` → конечный сценарий `demo.guided-tour`. '
             'Исполнитель наследует `LiveCVWorkflowExecution`; сцена и восстановление — `CanvasScene` '
             'и `CanvasCVFixture`; декоративный курсор — существующий `DemoCursor`; запуск готового файла — '
             '`RuntimeSearchSession`. Новый IPC, Python eval и альтернативный GUI test harness не вводятся.', '',
             'Тексты и кнопки управления находятся внутри снимаемого QWidget. Повторяемые действия используют '
             'найденные objectName, Qt-владельцев и преобразование координат изображения через Canvas. '
             'Физический курсор не перемещается. Плашка обозначает подготовку, выполнение и результат; '
             'По умолчанию работает голосовое сопровождение, текстовые подсказки скрыты; тексты доступны для субтитров. '
             'Открытие страницы явно называется навигацией, не выполнением её функций.', '',
             'Съёмка ограничена окном управляемого Screph. Чистые PNG снимаются с временно скрытыми '
             'элементами демонстрации без изменения размеров UI. Поток кадров снимается отдельно от Capture '
             'продукта; локальный FFmpeg собирает MP4 после завершения GUI-сценария. '
             'FFmpeg не устанавливается автоматически. Отказ записи не превращается в успешный фильм.', '',
             '## Статусы исполнения', '',
             '`full / scope=complete` сохраняет все главы, но любой неподключённый шаг даёт `blocked`, '
             'а не зелёный полный тур. `scope=connected` явно выбирает только автономное ядро. '
             '`chapter` исполняет настоящую транзитивную подготовку до записи главы. '
             '`website` делает те же операции, записывая только выбранные фрагменты. '
             'Разрывы и подготовка отражаются в JSON. `screenshots` выполняет действия и проверки, '
             'но не пишет непрерывный фильм.', '',
             'Пауза прекращает продвижение и исключается из монтажа; уже отправленный запрос обработки может завершиться. '
             'Отмена действует и на паузе. Длительные операции ожидаются по фактическому состоянию с timeout; '
             'неподключённые главы не запускают модель, обучение, камеру, драйвер, вход в аккаунт или сеть.', '',
             '## Последовательность глав', '',
             '| Глава | Ориентир | Подключено / всего шагов |', '|---|---:|---:|']
    for ch in d['chapters']:
        ss = [s for s in d['steps'] if s['chapter'] == ch['id']]
        seconds = sum(s['duration_s'] for s in ss)
        lines.append(f"| {ch['title']} | {seconds//60}:{seconds%60:02} | {sum(not s['gate'] for s in ss)} / {len(ss)} |")
    lines += ['', '## Покадровый план', '',
              'В каждой таблице полный текст. «План» в действиях неподключённого шага означает '
              'спецификацию будущего адаптера, а не исполнимую операцию этого пакета.', '']
    def cell(value: Any) -> str:
        if isinstance(value, list):
            value = '<br>'.join(str(x) for x in value)
        return str(value).replace('|', '\\|').replace('\n', '<br>')
    for s in d['steps']:
        shot = s['screenshot']
        lines += [f"### {s['id']} · {s['title']}", '', '| Поле | Значение |', '|---|---|']
        rows = [('Длительность', f"{s['duration_s']} с; сайт: {s['website_s']} с"),
                ('Глава / тип', f"{s['chapter']} / {s['kind']}"),
                ('Предусловия', s['requires_steps'] or ['Готовый изолированный source-runtime Screph']),
                ('Точные действия', s['actions']), ('Ожидаемый видимый результат', s['expected']),
                ('Надпись в кадре', s['on_screen']), ('Надпись после успеха', s['success_on_screen']),
                ('Полная озвучка / субтитры', s['narration']),
                ('Озвучка / субтитры для сайта', s.get('website_narration') or 'Не включён в website'),
                ('Кадр', f"clean/{shot['name']} и annotated/{shot['name']}"),
                ('Alt', shot['alt']), ('Целевой раздел', shot['section']),
                ('Проверки успешности', s['checks']), ('Зависимость', s['dependency']),
                ('Gate', s['gate'] or 'Нет внешнего gate; реальная операция всё равно может завершиться ошибкой'),
                ('Источники на базовом commit', s['sources'])]
        lines.extend(f'| {key} | {cell(value)} |' for key, value in rows)
        lines.append('')
    lines += ['## Недостающие подключения', '', '| Gate | Причина |', '|---|---|']
    lines += [f"| `{key}` | {cell(g['reason'])} |" for key, g in d['gates'].items()]
    lines += ['', '## Приёмка локальным Codex', '',
              'Сначала проверить patch и незакоммиченные изменения, затем focused tests, затем одну главу '
              'на настоящем Windows GUI и один повтор в той же управляемой сессии. Проверить паузу, отмену '
              'при обработке и отмену на паузе, чистые/аннотированные кадры, текст при 100/150% DPI, '
              'отсутствие поздних сигналов и финальный exit code управляемого процесса. '
              'Без этого пакет остаётся source-кандидатом, а не Windows/GUI-qualified реализацией.', '']
    return '\n'.join(lines)

if __name__ == '__main__':
    import argparse
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--plan', type=Path, required=True)
    a = p.parse_args()
    a.plan.parent.mkdir(parents=True, exist_ok=True)
    a.plan.write_text(render_plan(load()), encoding='utf-8')
