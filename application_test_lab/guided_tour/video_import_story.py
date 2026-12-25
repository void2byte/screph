"""One complete example instead of a lesson about the player's standard buttons."""
BASE_SHA = '17a4438d8497caa1113ce585daeadd74d6b78f9d'
ROWS = (('Подключить видео прохода детали',
  55,
  'Добавляем видео прохода детали через «Файлы / папки».',
  'Загружаем ролик, в котором деталь проходит контрольную линию. Проверяем доступные кадры до выбора события: '
  'один показанный кадр не подтверждает чтение всего видео.',
  'Ролик прочитан: 40 кадров. На Canvas остаётся первый кадр.',
  'import job success; video source identity; все 40 ordinal и RGB hash через production decoder; Canvas '
  'остаётся на первом кадре'),
 ('Получить кадр события на Canvas',
  35,
  'Переходим к кадру 21 на таймлайне.',
  'Выбираем момент, когда центр детали пересекает линию. Сверяем изображение Canvas с выбранным кадром видео. '
  'Так можно подготовить точный вход для разметки; анализ движения и экспорт кадра выполняются отдельно.',
  'На Canvas показан кадр пересечения из исходного видео.',
  'UI frame=21; source ordinal=20; Canvas pixels=accepted decoder frame; file hash и clip/asset/revision '
  'неизменны'))


def document():
    steps = []
    for i, (title, duration, caption, narration, visible, check) in enumerate(ROWS, 401):
        steps.append(dict(id=f'GT-{i}', chapter='video_import', action='video_import_panel',
            kind='operation', title=title, duration_s=duration, on_screen=caption,
            narration=narration, actions=[caption], expected=visible,
            success_on_screen=visible, checks=[check], gate=None,
            requires_steps=[] if i == 401 else ['GT-401'],
            website_s=duration, website_narration=narration,
            dependency='Source-runtime Screph, Qt, NumPy, встроенный OpenCV MJPEG writer и decoder auto. CLI FFmpeg не требуется.',
            screenshot=dict(name=f'video-import-{i-400:02}.png', alt=visible,
                            section='Видео / Кадр события / ' + title),
            sources=['screen_selector/capture/ui/media_source_picker.py:279-379',
                     'screen_selector/capture/application/media_import.py:72-296',
                     'screen_selector/capture/application/video_frame_scheduler.py:1389-1514',
                     'screen_selector/cv/timeline/frame_badge.py:22-83']))
    return dict(format='screph.guided-tour.v1', version='video-import-1.0.0', locale='ru_RU',
        base_sha=BASE_SHA, scenario_id='demo.guided-tour', seed=73129,
        title='Из видео — полезный кадр для анализа', gates={}, steps=steps,
        fixture_note='До показа создаётся настоящий AVI/MJPEG. Отдельного окна-проигрывателя нет. Аудит чтения не меняет кадр Canvas.',
        chapters=[dict(id='video_import', title='Импорт видео и кадр события')],
        presets={key: {} for key in ('full', 'website', 'chapter', 'screenshots')})
