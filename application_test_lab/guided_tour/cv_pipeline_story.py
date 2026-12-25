"""Result comparison and advanced editors; chapter texts and speech."""
BASE_SHA = '17a4438d8497caa1113ce585daeadd74d6b78f9d'
ROWS = (
    ('Отделить границу детали от точечных помех', 42,
     'Одна операция: Canny, пороги 50/150, сглаживание выключено.',
     'Ищем границу детали на изображении с точечными помехами. Canny реагирует на перепады яркости, поэтому без подготовки видит не только деталь, но и шум. Этот результат оставляем для сравнения.',
     'Первая маска содержит границу детали и лишние границы вокруг помех.',
     'Первая маска содержит границу детали и лишние границы вокруг помех.',
     'single_method/Edges; blur=0; accepted publication, текущий input; измерены помехи и покрытие контура'),
    ('Подготовить изображение перед поиском границ', 48,
     'Выбираем готовый шаблон Median Blur → Canny и запускаем цепочку.',
     'В этой схеме результат сглаживания становится входом поиска границ. Важен порядок шагов: сначала убрать одиночные точки, затем вычислить контур. Выбираем готовую цепочку, а не строим граф с нуля. Проверяем обе стороны результата: меньше помех и сохранённая граница детали.',
     'Новая маска чище; граница детали сохранилась. Исходное изображение не изменено.',
     'Новая маска чище; граница детали сохранилась. Исходное изображение не изменено.',
     'ровно preprocess_median_blur → canny; stage IDs/params в запросе и trace; noise -90% или лучше, boundary coverage ≥98%, source unchanged'),
    ('Разобраться во вкладе каждого шага', 24,
     'Иконка раскрывает цепочку в отдельном окне. Карточки открывают результаты шагов.',
     'Когда схема растёт, компактной панели становится тесно. Иконка открывает тот же редактор в большом окне. Здесь можно видеть порядок операций и рассматривать результат каждой: сглаживание убирает одиночные точки, а Canny выделяет оставшуюся границу. Так легче понять, на каком шаге возникла проблема, и выбрать, что настраивать.',
     'В большом окне показаны результаты сглаживания и поиска границ.',
     'В большом окне показаны результаты сглаживания и поиска границ.',
     'CVExpandChain icon click; same linear editor rehosted; exact two accepted stage images displayed'),
    ('Увидеть связи операций в графе', 20,
     'Иконка графа открывает отдельное окно. «Автораскладка» упорядочивает узлы, «Уместить» показывает схему целиком.',
     'В графе порядок обработки виден по связям между узлами. Большое окно оставляет больше места для схемы и её настроек. Это удобно, когда требуется добавить ветви обработки или сравнить несколько путей. Сейчас рассматриваем устройство уже выбранной последовательности: сглаживание связано с поиском границ.',
     'В отдельном окне видны узлы Median Blur и Canny и связи графа.',
     'В отдельном окне видны узлы сглаживания и поиска границ и связи графа.',
     'CVExpandGraph icon click; same graph editor rehosted; real Auto layout changes only positions; node cards do not overlap; nodes/edges visible; graph execution not claimed'),
    ('Вернуться к изображению и результату', 18,
     'Закрываем расширенное окно и возвращаем цепочку в панель компьютерного зрения.',
     'Отдельное окно помогает разобраться в схеме, а панель рядом с изображением — оценить её результат. При закрытии редактор возвращается на место. Схему не нужно копировать или собирать заново. Повторный запуск той же цепочки даёт тот же чистый контур.',
     'Редакторы вернулись в панель; схема сохранена, повторная маска совпадает.',
     'Редакторы вернулись в панель. Схема сохранена, повторный результат совпадает.',
     'same editor instances restored; processing parameters and edges unchanged; graph positions intentionally rearranged; fresh accepted pipeline publication equals previous mask'),
)


def document():
    steps = []
    for i, (title, seconds, caption, narration, expected, result_narration, check) in enumerate(ROWS, 501):
        steps.append(dict(id=f'GT-{i}', chapter='cv_pipeline', action='cv_pipeline_panel',
            kind='operation', title=title, duration_s=seconds, on_screen=caption,
            narration=narration, actions=[caption], expected=expected,
            success_on_screen=expected, result_narration=result_narration, checks=[check], gate=None,
            requires_steps=[] if i == 501 else [f'GT-{i-1}'],
            website_s=seconds, website_narration=narration,
            dependency='Готовый source-runtime Screph/Qt/NumPy/OpenCV; локальные Median Blur и Canny, без моделей и сети.',
            screenshot=dict(name=f'cv-pipeline-{i-500:02}.png', alt=expected,
                            section='Компьютерное зрение / Цепочка подавления точечных помех / ' + title),
            sources=['screen_selector/cv/methods/preprocess/method.py:186-212',
                     'screen_selector/cv/pipeline/ui/editor_presets.py:28-128',
                     'screen_selector/cv/pipeline/engine.py:542-811',
                     'screen_selector/cv/pipeline/stage_gallery.py:463-976']))
    return dict(format='screph.guided-tour.v1', version='cv-pipeline-1.2.0', locale='ru_RU',
        base_sha=BASE_SHA, scenario_id='demo.guided-tour', seed=73129,
        title='Чистый контур детали: схема из двух операций', steps=steps, gates={},
        fixture_note='До показа подготовлены только изображение, ROI и учебный пресет в отдельной библиотеке. В кадре — выбор готовой цепочки, не создание с нуля. Результаты заранее не вычисляются.',
        chapters=[dict(id='cv_pipeline', title='Схема из двух операций обработки')],
        presets={key: {} for key in ('full', 'website', 'chapter', 'screenshots')})
