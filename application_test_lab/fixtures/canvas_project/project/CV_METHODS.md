# Схемы обработки проекта

Режим передачи: **Код**.

Используйте переданные функции и их полные исходники. Параметры в исходном проекте остаются данными редактирования схемы; не восстанавливайте по ним вторую реализацию алгоритмов.

Индекс точной генерации: [cv_delivery.json](cv_delivery.json).

Генерация: `3025f6c4fc678472327645639957fc6bb6684cf1b1ce7440d026836d306b51b8`.

Функции доступны через `from cv_methods import CV_METHODS`; вызов `CV_METHODS[subject_id](image)` принимает изображение с геометрией, типом и порядком каналов из manifest.json выбранной схемы. Не подавайте результат обработки повторно вместо исходного изображения.

## Настроенные схемы

- `run:run_cv_result__20260926_130447_487573`: `cv_methods.cv_bbfccf30da407db5.pipeline:run`; [контракт](cv_methods/cv_bbfccf30da407db5/manifest.json).
- `run:run_cv_result__20260926_130530_157637`: `cv_methods.cv_0d1a89a87c5f08f9.pipeline:run`; [контракт](cv_methods/cv_0d1a89a87c5f08f9/manifest.json).

## Зависимости

- `numpy>=1.24`
- `opencv-python>=4.8`

## Проверка и ручные изменения

Состояние этой поставки: **не проверено**. Генерация исходников не означает совпадения результатов. В панели компьютерного зрения можно открыть исходники и сравнить исполнение на зафиксированных входных изображениях. После правок сравнивайте именно изменённые файлы в том же окружении; отчёт другой генерации не подтверждает эту поставку.

При повторном сохранении обновляются только неизменённые генерируемые файлы. Конфликт с правками требует решения пользователя; не подменяйте его переходом к параметрам.

## Полные исходники и служебные файлы

- [cv_methods/__init__.py](cv_methods/__init__.py): `8ac22b2ce265c57f914b9fae9b9a94c1a298e0d97808b9b3391fe48d0483918b`.
- [cv_methods/cv_0d1a89a87c5f08f9/__init__.py](cv_methods/cv_0d1a89a87c5f08f9/__init__.py): `e5ae4777fdefd2f6ccb4b85510d497d4d51e0df8bec7aa36a3fcf44a77418c4b`.
- [cv_methods/cv_0d1a89a87c5f08f9/_runtime.py](cv_methods/cv_0d1a89a87c5f08f9/_runtime.py): `4506b583ee4fee2c490ef57504f3327eb5c4e709b7f06980e5be1d125dc65dfb`.
- [cv_methods/cv_0d1a89a87c5f08f9/_trace.py](cv_methods/cv_0d1a89a87c5f08f9/_trace.py): `564436dc6b8f43726c2d13e440fa3584b1c4a9445536813318ef55cf7a32b8bd`.
- [cv_methods/cv_0d1a89a87c5f08f9/algorithms/__init__.py](cv_methods/cv_0d1a89a87c5f08f9/algorithms/__init__.py): `66f73f47ca9fd6ff8a2216a207d401c457d7ca252d2de691b41ab2280a985f28`.
- [cv_methods/cv_0d1a89a87c5f08f9/algorithms/contours.py](cv_methods/cv_0d1a89a87c5f08f9/algorithms/contours.py): `0f338b6b13a3fc7d868b437fc8e21a0cf2d4f5656e0272933158a6b833d94e24`.
- [cv_methods/cv_0d1a89a87c5f08f9/algorithms/edges.py](cv_methods/cv_0d1a89a87c5f08f9/algorithms/edges.py): `967666eb4a0af5a8b489e8eebd3628f39e35e1e30c8c06a0c28a90f1e12a9d49`.
- [cv_methods/cv_0d1a89a87c5f08f9/algorithms/frame_operations.py](cv_methods/cv_0d1a89a87c5f08f9/algorithms/frame_operations.py): `ff766e422b6fe72f48e5210a7b43e422e4629385de53b8f12862880fa9cf6e94`.
- [cv_methods/cv_0d1a89a87c5f08f9/algorithms/mask_ops.py](cv_methods/cv_0d1a89a87c5f08f9/algorithms/mask_ops.py): `5e0eaa5629c23e6df4ed0ddcf1394b843fcc9d47b1ad05d086269c4d69a468ef`.
- [cv_methods/cv_0d1a89a87c5f08f9/manifest.json](cv_methods/cv_0d1a89a87c5f08f9/manifest.json): `3e13a792bad08f0512dc6df70ea01244d09f1b65126c0633707034613919b2fc`.
- [cv_methods/cv_0d1a89a87c5f08f9/pipeline.py](cv_methods/cv_0d1a89a87c5f08f9/pipeline.py): `e0179b18c0b7cf79c0b677a9817ae761f9a21641dc3983a5c7f1272653976fff`.
- [cv_methods/cv_0d1a89a87c5f08f9/requirements.txt](cv_methods/cv_0d1a89a87c5f08f9/requirements.txt): `66df686c40b883ccd0357d1fb09cb13e92f76dcda7d2f109185b9e957729bdf7`.
- [cv_methods/cv_0d1a89a87c5f08f9/verify_candidate.py](cv_methods/cv_0d1a89a87c5f08f9/verify_candidate.py): `21e0ffb832fad6eb7e3936e981054d24c89a19c45819ed8d2ec389e0d56ac178`.
- [cv_methods/cv_bbfccf30da407db5/__init__.py](cv_methods/cv_bbfccf30da407db5/__init__.py): `e5ae4777fdefd2f6ccb4b85510d497d4d51e0df8bec7aa36a3fcf44a77418c4b`.
- [cv_methods/cv_bbfccf30da407db5/_runtime.py](cv_methods/cv_bbfccf30da407db5/_runtime.py): `4506b583ee4fee2c490ef57504f3327eb5c4e709b7f06980e5be1d125dc65dfb`.
- [cv_methods/cv_bbfccf30da407db5/_trace.py](cv_methods/cv_bbfccf30da407db5/_trace.py): `564436dc6b8f43726c2d13e440fa3584b1c4a9445536813318ef55cf7a32b8bd`.
- [cv_methods/cv_bbfccf30da407db5/algorithms/__init__.py](cv_methods/cv_bbfccf30da407db5/algorithms/__init__.py): `66f73f47ca9fd6ff8a2216a207d401c457d7ca252d2de691b41ab2280a985f28`.
- [cv_methods/cv_bbfccf30da407db5/algorithms/contours.py](cv_methods/cv_bbfccf30da407db5/algorithms/contours.py): `0f338b6b13a3fc7d868b437fc8e21a0cf2d4f5656e0272933158a6b833d94e24`.
- [cv_methods/cv_bbfccf30da407db5/algorithms/edges.py](cv_methods/cv_bbfccf30da407db5/algorithms/edges.py): `967666eb4a0af5a8b489e8eebd3628f39e35e1e30c8c06a0c28a90f1e12a9d49`.
- [cv_methods/cv_bbfccf30da407db5/algorithms/frame_operations.py](cv_methods/cv_bbfccf30da407db5/algorithms/frame_operations.py): `ff766e422b6fe72f48e5210a7b43e422e4629385de53b8f12862880fa9cf6e94`.
- [cv_methods/cv_bbfccf30da407db5/algorithms/mask_ops.py](cv_methods/cv_bbfccf30da407db5/algorithms/mask_ops.py): `5e0eaa5629c23e6df4ed0ddcf1394b843fcc9d47b1ad05d086269c4d69a468ef`.
- [cv_methods/cv_bbfccf30da407db5/manifest.json](cv_methods/cv_bbfccf30da407db5/manifest.json): `f055acc9acf5e3329011f5ccb49bd616f6e185b8b6c308675cc1443a3ed82f2c`.
- [cv_methods/cv_bbfccf30da407db5/pipeline.py](cv_methods/cv_bbfccf30da407db5/pipeline.py): `eb2a18580db1c5523d2b4bec81594e6a0c14c70be2d7e7a90792010d929f1a2f`.
- [cv_methods/cv_bbfccf30da407db5/requirements.txt](cv_methods/cv_bbfccf30da407db5/requirements.txt): `66df686c40b883ccd0357d1fb09cb13e92f76dcda7d2f109185b9e957729bdf7`.
- [cv_methods/cv_bbfccf30da407db5/verify_candidate.py](cv_methods/cv_bbfccf30da407db5/verify_candidate.py): `21e0ffb832fad6eb7e3936e981054d24c89a19c45819ed8d2ec389e0d56ac178`.
