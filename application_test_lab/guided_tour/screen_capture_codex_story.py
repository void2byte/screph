"""An independent Codex variant based on capture-followup.txt; text for a beginner."""
from .scenario import BASE_SHA

ROWS = (('Выбрать экранный источник',
  20,
  'Захват → Экран → Запись по таймеру.',
  'Выбираем экран как источник и записываем кадры через равные интервалы. '
  'Затем укажем нужное окно и частоту записи.',
  'Выбран экранный источник и запись по таймеру.',
  'source_type=screen; strategy=timed; mode=automatic'),
 ('Выбрать только учебное окно',
  24,
  'Область → Выбранное окно. Обновляем список и выбираем Screph Tour Target.',
  'Выбираем собственное учебное окно с движущейся фигурой и выключаем захват курсора. Область захвата '
  'определяет, какие пиксели получаем; рамку для обработки выберем уже на кадре.',
  'Выбрано собственное учебное окно; курсор захвата выключен.',
  'selected_window; HWND/PID/title совпадают с дочерним fixture-процессом'),
 ('Настроить частоту',
  18,
  'Устанавливаем 4 кадра в секунду.',
  'Задаём четыре кадра в секунду для короткой последовательности. Частота поступления кадров не меняет '
  'скорость самого движения в окне.',
  'Поле FPS и настройки источника показывают 4.',
  'capture settings fps=4; выбранная цель не изменилась'),
 ('Записать и остановить',
  22,
  'Нажимаем запись, наблюдаем поступление кадров, затем нажимаем остановку записи.',
  'Следим за движением фигуры и счётчиком кадров, затем останавливаем запись. '
  'Счётчик больше не увеличивается, а полученную последовательность можно просмотреть на таймлайне.',
  'Запись остановлена; полученные кадры доступны на таймлайне.',
  'real window capture; >=8 кадров; монотонные timestamp; разные пиксели; storage=automatic; owner stopped'))


def document():
    steps = []
    for i, (title, seconds, caption, narration, visible, check) in enumerate(ROWS, 401):
        steps.append(dict(id=f'GT-{i}', chapter='screen_capture_codex', action='capture_codex',
            kind='operation', title=title, duration_s=seconds, on_screen=caption,
            narration=narration, actions=[caption], expected=visible, success_on_screen=visible,
            checks=[check], requires_steps=[] if i == 401 else [f'GT-{i-1}'], gate=None,
            website_s=0, website_narration='',
            dependency='Windows, рабочий штатный WGC; отдельное собственное Qt-окно, без моделей/сети.',
            screenshot=dict(name=f'capture-codex-{i-400:02}.png', alt=visible, section='Захват окна'),
            sources=['screen_selector/capture/ui/scope_picker.py',
                     'screen_selector/capture/application/recording_controller.py',
                     'screen_selector/capture/modes/native_capture_processor.py']))
    return dict(format='screph.guided-tour.v1', version='screen-capture-codex-2', locale='ru_RU',
        base_sha=BASE_SHA, scenario_id='demo.guided-tour', seed=73129,
        title='Запись собственного окна и просмотр кадров',
        fixture_note='Отдельное окно с синтетическим рисунком готовится до записи. Кадры получает настоящий WGC.',
        chapters=[dict(id='screen_capture_codex', title='Захват окна')], gates={}, steps=steps,
        presets={key: {} for key in ('full', 'website', 'chapter', 'screenshots')})
