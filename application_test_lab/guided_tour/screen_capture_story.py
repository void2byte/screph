"""The only source of the Russian texts of the screen_capture chapter."""
BASE_SHA = '17a4438d8497caa1113ce585daeadd74d6b78f9d'
ROWS = (('Выбрать экранный источник',
  18,
  'Источник «Экран». Записываем кадры через равные интервалы.',
  'Выбираем источник «Экран» и запись по времени. Для этой задачи нужны изображения одного окна; действия '
  'клавиатуры и мыши здесь не записываются.',
  'Выбраны «Экран» и запись по времени.',
  'source_type=screen; recording_strategy=timed'),
 ('Выбрать только учебное окно',
  24,
  '«Выбранное окно» → обновить список → Screph Capture Lesson. Курсор в захвате выключен.',
  'В списке выбираем только учебное окно, не весь рабочий стол. Отключаем курсор, чтобы он не перекрывал '
  'фигуру и не попадал в будущую обработку.',
  'Выбрано учебное окно; запись указателя мыши выключена.',
  'HWND/PID/title/class picker равны fixture; cursor=false'),
 ('Настроить частоту',
  18,
  'Меняем частоту с 8 на 4 кадра в секунду.',
  'Задаём четыре кадра в секунду. Это выборка примерно через четверть секунды: быстрые изменения между кадрами '
  'могут не попасть в запись. Для короткого примера такой частоты достаточно.',
  'Поле частоты показывает 4 кадра в секунду.',
  'fps=4; реальный RecordingController timer interval=250 мс'),
 ('Записать короткую последовательность',
  18,
  '«Запись» → наблюдаем кадры → «Стоп зап.».',
  'Запускаем запись и смотрим на изменение рисунка и счётчика кадров. Затем останавливаем источник; убедимся, '
  'что счётчик больше не растёт, а полученные кадры остаются доступны.',
  'Запись остановлена; последовательность кадров доступна для дальнейшего выбора и обработки.',
  '8..48 кадров; native window identity и pixel markers; возрастающее время; WGC stopped'))


def document():
    steps = []
    for i, (title, duration, caption, narration, visible, check) in enumerate(ROWS, 301):
        steps.append(dict(id=f'GT-{i}', chapter='screen_capture', action='screen_capture_panel',
            kind='operation', title=title, duration_s=duration, on_screen=caption,
            narration=narration, actions=[caption], expected=visible,
            success_on_screen=visible, checks=[check], gate=None,
            requires_steps=[] if i == 301 else [f'GT-{i-1}'],
            website_s=duration, website_narration=narration,
            dependency='Windows/Qt windows, установленный windows-capture и рабочий WGC; без скачиваний.',
            screenshot=dict(name=f'screen-capture-{i-300:02}.png', alt=visible,
                            section='Захват / Одно окно / ' + title),
            sources=['screen_selector/capture/ui/scope_picker.py:61-146',
                     'screen_selector/capture/application/recording_controller.py:196-371',
                     'screen_selector/capture/modes/native_capture_processor.py:174-272']))
    return dict(format='screph.guided-tour.v1', version='screen-capture-1.1.0', locale='ru_RU',
        base_sha=BASE_SHA, scenario_id='demo.guided-tour', seed=73129,
        title='Захват одного учебного окна', gates={}, steps=steps,
        fixture_note='До показа создано отдельное Qt-окно и изолированы настройки учебной записи. Кадры получает только настоящий WGC.',
        chapters=[dict(id='screen_capture', title='Захват экрана: одно окно')],
        presets={key: {} for key in ('full', 'website', 'chapter', 'screenshots')})
