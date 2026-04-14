import os
import re

from defusedxml import ElementTree as ET


def load_source_mapping(mapping_file_path):
    """
    Загружает файл соответствия ID -> source.
    Возвращает словарь {номер: {'context': str, 'source': str}}.
    """
    mapping = {}
    try:
        with open(mapping_file_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.rstrip("\n")
                if not line:
                    continue
                # Формат: номер|контекст|source_текст
                parts = line.split("|", 2)
                if len(parts) == 3:
                    num = int(parts[0])
                    context = parts[1].replace("\\|", "|")
                    source = parts[2].replace("\\n", "\n").replace("\\|", "|")
                    mapping[num] = {"context": context, "source": source}
    except FileNotFoundError:
        print(f"Файл соответствия не найден: {mapping_file_path}")
    except Exception as e:
        print(f"Ошибка чтения файла соответствия: {e}")
    return mapping


def load_translations(translated_file_path):
    """
    Загружает переводы из файла.
    Возвращает словарь {номер: перевод}.
    """
    translations = {}
    try:
        with open(translated_file_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.rstrip("\n")
                if not line:
                    continue
                match = re.match(r"(\d+):\s*(.*)", line)
                if match:
                    index = int(match.group(1))
                    text = match.group(2).replace("\\n", "\n")
                    translations[index] = text
    except FileNotFoundError:
        print(f"Файл переводов не найден: {translated_file_path}")
    except Exception as e:
        print(f"Ошибка чтения файла переводов: {e}")
    return translations


def insert_translations_from_file(
    ts_file_path, translated_file_path, mapping_file_path
):
    """
    Вставляет переведенные строки из текстового файла в .ts файл, используя
    файл соответствия для надёжного сопоставления.

    Args:
        ts_file_path (str): Путь к .ts файлу для обновления.
        translated_file_path (str): Путь к файлу с переводами.
        mapping_file_path (str): Путь к файлу соответствия source_mapping.txt.
    """
    # Загружаем маппинг и переводы
    source_mapping = load_source_mapping(mapping_file_path)
    if not source_mapping:
        print("Не удалось загрузить файл соответствия. Прерывание.")
        return

    translations = load_translations(translated_file_path)
    if not translations:
        print("Файл с переводами пуст или имеет неверный формат.")
        return

    try:
        tree = ET.parse(ts_file_path)
        root = tree.getroot()

        # Создаём словарь для быстрого поиска: (context, source) -> translation_text
        lookup = {}
        for num, trans_text in translations.items():
            if num in source_mapping:
                ctx = source_mapping[num]["context"]
                src = source_mapping[num]["source"]
                lookup[(ctx, src)] = trans_text

        updated_count = 0
        not_found_count = 0
        skipped_count = 0

        for context in root.findall("context"):
            context_name = context.find("name")
            context_name_text = (
                context_name.text
                if context_name is not None and context_name.text
                else ""
            )

            for message in context.findall("message"):
                source = message.find("source")
                translation = message.find("translation")

                if source is None or source.text is None:
                    continue

                source_text = source.text.strip()
                key = (context_name_text, source_text)

                if key in lookup:
                    trans_text = lookup[key]

                    if translation is not None:
                        # Проверяем, нужно ли обновлять
                        if (
                            translation.get("type") == "unfinished"
                            or not translation.text
                        ):
                            translation.text = trans_text
                            if "type" in translation.attrib:
                                del translation.attrib["type"]
                            updated_count += 1
                        else:
                            # Уже есть перевод, пропускаем
                            skipped_count += 1
                    else:
                        # Если тега translation нет, создаем его
                        translation = ET.SubElement(message, "translation")
                        translation.text = trans_text
                        updated_count += 1

        # Сохранение изменений
        tree.write(ts_file_path, encoding="utf-8", xml_declaration=True)
        print(f"Переводы успешно вставлены. Файл {ts_file_path} обновлен.")
        print(f"  Обновлено: {updated_count}")
        print(f"  Пропущено (уже переведены): {skipped_count}")
        print(f"  Всего переводов в файле: {len(translations)}")

    except FileNotFoundError as e:
        print(f"Файл не найден: {e.filename}")
    except ET.ParseError as e:
        print(f"Ошибка парсинга XML: {e}")
    except Exception as e:
        print(f"Произошла ошибка: {e}")


if __name__ == "__main__":
    script_dir = os.path.dirname(os.path.abspath(__file__))
    project_root = os.path.abspath(os.path.join(script_dir, "..", "..", ".."))

    # Пути к файлам
    ts_file_to_update = os.path.join(project_root, "i18n", "en_US_auto.ts")
    translated_txt_file = os.path.join(script_dir, "translated.txt")
    mapping_file = os.path.join(script_dir, "source_mapping.txt")

    # Проверяем наличие необходимых файлов
    if not os.path.exists(translated_txt_file):
        print(f"Файл с переводами не найден: {translated_txt_file}")
        print("Пожалуйста, создайте его и добавьте переводы.")
    elif not os.path.exists(mapping_file):
        print(f"Файл соответствия не найден: {mapping_file}")
        print(
            "Пожалуйста, сначала запустите extract_strings.py для создания файла соответствия."
        )
    else:
        insert_translations_from_file(
            ts_file_to_update, translated_txt_file, mapping_file
        )
