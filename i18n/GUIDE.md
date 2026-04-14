# Полный цикл локализации Screph

Краткая памятка по рабочему циклу перевода Qt-строк в проекте.

## Быстрый старт

```powershell
# Из корня репозитория
python i18n/tools/run_lupdate.py
python i18n/tools/llm_translator/extract_strings.py
# Перевести тексты без использования сторонних сервисов i18n/tools/llm_translator/for_translation.txt -> translated.txt
python i18n/tools/llm_translator/insert_translations.py
python i18n/tools/run_lrelease.py
```

Если нужно исправить только несколько строк и исходные тексты в коде не менялись, можно
отредактировать `i18n/en_US_auto.ts` вручную и сразу запустить:

```powershell
python i18n/tools/run_lrelease.py
```

## Что важно помнить

- Перед переводом строк из кода всегда запускайте `run_lupdate.py`.
- Для пакетного перевода используйте `extract_strings.py` и `insert_translations.py`.
- В `translated.txt` номера строк должны совпадать с `for_translation.txt`.
- Сохраняйте `\n`, `{placeholders}`, `%s`, `%d`, `%p%`, HTML-теги и emoji как есть.
- Не редактируйте `source_mapping.txt` вручную.
- После любых изменений `.ts` обязательно пересобирайте `.qm`.

## Когда что запускать

### Изменился UI-код

1. `python i18n/tools/run_lupdate.py`
2. `python i18n/tools/llm_translator/extract_strings.py`
3. Переведите строки в `translated.txt`
4. `python i18n/tools/llm_translator/insert_translations.py`
5. `python i18n/tools/run_lrelease.py`

### Нужно поправить пару строк

1. Отредактируйте `i18n/en_US_auto.ts`
2. Запустите `python i18n/tools/run_lrelease.py`

### Нужна проверка результата

1. Запустите приложение
2. Переключите язык интерфейса
3. Проверьте видимые строки в изменённых окнах

## Практика, которая сработала лучше всего

- Переводить батчами по контекстам, а не пытаться закрыть весь файл сразу.
- Держать `translated.txt` коротким и актуальным для текущей пачки.
- Сначала обновлять `.ts` через `lupdate`, а уже потом переводить.
- После крупных изменений переводов сразу пересобирать `.qm`, не откладывая.
- Если `extract_strings.py` неожиданно ничего не нашёл, сначала проверьте, что `run_lupdate.py` был запущен после последних изменений UI.

## Структура файлов

```text
i18n/
├── GUIDE.md
├── README_TRANSLATION.md
├── en_US_auto.ts
├── en_US_auto.qm
├── ru_RU_auto.ts
├── ru_RU_auto.qm
└── tools/
    ├── run_lupdate.py
    ├── run_lrelease.py
    └── llm_translator/
        ├── extract_strings.py
        ├── insert_translations.py
        ├── fix_unfinished_translations.py
        ├── for_translation.txt
        ├── translated.txt
        └── source_mapping.txt
```

## Примечание

Каталог `i18n/translations/en_US.ts` сейчас является пустым служебным файлом и не
участвует в основном цикле перевода. Основной рабочий поток идёт через `*_auto.ts`
и инструменты из `i18n/tools/llm_translator/`.
