# Руководство по использованию инструментов для локализации

## Краткий обзор скриптов

| Скрипт | Назначение |
|--------|------------|
| `run_lupdate.py` | Сканирует исходный код и обновляет .ts файлы с новыми строками |
| `run_lrelease.py` | Компилирует .ts файлы в бинарные .qm для использования в приложении |
| `find_cyrillic_strings.py` | Ищет кириллические строки, требующие интернационализации |
| `llm_translator/extract_strings.py` | Извлекает непереведённые строки в `for_translation.txt` |
| `llm_translator/insert_translations.py` | Вставляет переводы из `translated.txt` в .ts файл |
| `llm_translator/fix_unfinished_translations.py` | Удаляет атрибут `unfinished` у переведённых строк |

---

## Стандартные инструменты Qt

### `run_lupdate.py`

**Назначение:**
Сканирует исходный код проекта на наличие строк, обёрнутых в `tr()`, и обновляет файлы `ru_RU_auto.ts` и `en_US_auto.ts`.

**Использование:**
```powershell
python i18n/tools/run_lupdate.py
```

### `run_lrelease.py`

**Назначение:**
Компилирует текстовые файлы `.ts` в бинарные файлы `.qm`. Приложение использует именно `.qm` файлы.

**Использование:**
```powershell
python i18n/tools/run_lrelease.py
```

---

## Инструменты для перевода с помощью LLM (`llm_translator/`)

Эта группа инструментов предназначена для пакетного перевода строк с использованием больших языковых моделей.

### Архитектура

Скрипты используют **систему точного сопоставления** для надёжной вставки переводов:

1. `extract_strings.py` создаёт **два файла**:
   - `for_translation.txt` — строки для перевода (номер: текст)
   - `source_mapping.txt` — маппинг для точного сопоставления (номер|контекст|исходный_текст)

2. `insert_translations.py` использует `source_mapping.txt` для вставки переводов по **уникальному ключу (контекст + исходный текст)**, а не по порядковому номеру.

Это гарантирует, что переводы всегда вставляются в правильные строки, даже если порядок строк в `.ts` файле изменился.

### Рабочий процесс

#### Шаг 1: Извлечение строк

```powershell
python i18n/tools/llm_translator/extract_strings.py
```

**Результат:**
- `i18n/tools/llm_translator/for_translation.txt` — строки для перевода
- `i18n/tools/llm_translator/source_mapping.txt` — файл соответствия

#### Шаг 2: Перевод строк

Откройте `for_translation.txt`, переведите содержимое и сохраните результат в `translated.txt`, **сохраняя нумерацию**.

**Пример `for_translation.txt`:**
```
1: Открыть файл
2: Сохранить проект
3: Настройки
```

**Пример `translated.txt` (для английского):**
```
1: Open File
2: Save Project
3: Settings
```

#### Шаг 3: Вставка переводов

```powershell
python i18n/tools/llm_translator/insert_translations.py
```

#### Шаг 4 (опционально): Исправление статусов

```powershell
python i18n/tools/llm_translator/fix_unfinished_translations.py i18n/en_US_auto.ts
```

---

## Полный цикл локализации

```powershell
# 1. Обновите источники
python i18n/tools/run_lupdate.py

# 2. Извлеките строки для перевода
python i18n/tools/llm_translator/extract_strings.py

# 3. Переведите for_translation.txt → translated.txt

# 4. Вставьте переводы
python i18n/tools/llm_translator/insert_translations.py

# 5. (Опционально) Исправьте статусы
python i18n/tools/llm_translator/fix_unfinished_translations.py i18n/en_US_auto.ts

# 6. Скомпилируйте для приложения
python i18n/tools/run_lrelease.py
```

---

## Формат файлов

### `for_translation.txt`
```
НОМЕР: ИСХОДНЫЙ_ТЕКСТ
```
Многострочный текст записывается с `\n` вместо реальных переносов.

### `source_mapping.txt`
```
НОМЕР|КОНТЕКСТ|ИСХОДНЫЙ_ТЕКСТ
```
Символ `|` используется как разделитель. Экранирование: `\|` для `|`, `\n` для переноса строки.

### `translated.txt`
```
НОМЕР: ПЕРЕВЕДЁННЫЙ_ТЕКСТ
```
Формат идентичен `for_translation.txt`.