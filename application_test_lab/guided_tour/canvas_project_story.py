"""Main complete route of a project author; no optional modules."""
from copy import deepcopy


def document():
    from .scenario import load
    d = deepcopy(load())
    d['version'] = 'canvas-project-4.1.0'
    d['chapters'] = [dict(id='canvas_project', title='Создание и сохранение проекта Canvas')]
    originals = {s['id']: s for s in d['steps']}
    ids = ['GT-010', 'GT-020', 'GT-021', 'GT-022', 'GT-025', 'GT-026',
           'GT-030', 'GT-031', 'GT-050', 'GT-052']
    originals['GT-022'] = deepcopy(originals['GT-021'])
    originals['GT-052'] = deepcopy(originals['GT-050'])
    changes = {
        'GT-010': ('Открыть изображения', 'Выбираем PNG в менеджере источников.',
                   'Выбираем три кадра задачи: исходный, со смещённой деталью и без неё. Первый используем для разметки; остальные понадобятся программе для проверки поиска.'),
        'GT-022': ('Уточнить рамку', 'Перемещаем рамку; отмена возвращает её на деталь.',
                   'Сдвигаем рамку образца и проверяем отмену и повтор изменения. Так ошибку геометрии можно исправить без повторного создания объекта; в конце возвращаем рамку на деталь.'),
        'GT-050': ('Сохранить проект', 'Сохраняем изображение, разметку, связи и результаты CV.',
                   'Сохраняем изображения, геометрию, описания, связь и маски. После открытия проверим сами данные, а не только наличие имени проекта в списке.'),
        'GT-052': ('Открыть сохранённый проект', 'Загружаем проект в менеджере проектов.',
                   'Открываем сохранённый проект заново. Проверяем положение рамок, описание задачи, связь с ориентиром и обе маски: они должны относиться к прежним областям.'),
    }
    proofs = {
        'GT-010': ('Три PNG загружены; Canvas показывает пиксели первого изображения.',
                   'screen_selector/capture/ui/media_source_picker.py'),
        'GT-022': ('Жест изменил рамку; Undo/Redo восстановили обе геометрии.',
                   'application_test_lab/canvas/scene.py'),
        'GT-050': ('Пакет проекта сохранён в учебном workspace и прочитан штатным reader.',
                   'screen_selector/selector/persistence/project_package_reader.py'),
        'GT-052': ('Повторное открытие восстановило геометрию, пиксели, описания, связи и CV.',
                   'screen_selector/selector/project_io/dialog.py'),
    }
    visible_results = {
        'GT-010': 'На Canvas исходный кадр; ещё два изображения доступны для проверки поиска.',
        'GT-022': 'Отмена и повтор изменили геометрию; в конце рамка снова находится на детали.',
        'GT-050': 'Проект сохранён вместе с изображениями и результатами обработки.',
        'GT-052': 'Повторно открыты прежние рамки, описания, связь и две маски.',
    }
    steps = []
    for identity in ids:
        s = originals[identity]
        s.update(id=identity, chapter='canvas_project', requires_steps=[steps[-1]['id']] if steps else [])
        if identity in changes:
            s.update(action='canvas_project_panel', title=changes[identity][0],
                     on_screen=changes[identity][1], narration=changes[identity][2],
                     website_narration=changes[identity][2], gate=None, kind='operation',
                     expected=proofs[identity][0],
                     success_on_screen=visible_results[identity], result_narration=visible_results[identity],
                     dependency='Локальный изолированный проект без внешних сервисов.',
                     actions=[changes[identity][1]], checks=[proofs[identity][0]],
                     sources=['application_test_lab/guided_tour/canvas_project.py', proofs[identity][1]])
        s['screenshot'] = dict(s['screenshot'], name=f'canvas-project-{len(steps)+1:02d}.png')
        steps.append(s)
    d['steps'], d['gates'] = steps, {}
    return d
