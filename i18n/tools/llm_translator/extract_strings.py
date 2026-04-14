import os
import hashlib

from defusedxml import ElementTree as ET


def extract_strings_for_translation(ts_file_path, output_file_path, id_file_path):
    """
    Извлекает непереведенные строки из .ts файла и сохраняет их в текстовый файл.
    Также сохраняет файл соответствия ID -> source текста для надёжной вставки обратно.

    Args:
        ts_file_path (str): Путь к входному .ts файлу.
        output_file_path (str): Путь к выходному файлу для перевода.
        id_file_path (str): Путь к файлу с соответствием ID -> source.
    """
    try:
        tree = ET.parse(ts_file_path)
        root = tree.getroot()

        strings_to_translate = []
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

                if source is not None and source.text is not None:
                    # Проверяем, нужно ли переводить строку
                    if (
                        translation is None
                        or translation.get("type") == "unfinished"
                        or not translation.text
                    ):
                        source_text = source.text.strip()
                        # Создаём уникальный ID на основе контекста и source текста
                        unique_key = f"{context_name_text}::{source_text}"
                        strings_to_translate.append(
                            {
                                "context": context_name_text,
                                "source": source_text,
                                "key": unique_key,
                            }
                        )

        # Сохраняем строки для перевода (только текст с номерами)
        with open(output_file_path, "w", encoding="utf-8") as f:
            for i, item in enumerate(strings_to_translate):
                # Заменяем переносы строк на \n для удобства
                text = item["source"].replace("\n", "\\n")
                f.write(f"{i + 1}: {text}\n")

        # Сохраняем файл соответствия ID -> source для надёжной вставки
        with open(id_file_path, "w", encoding="utf-8") as f:
            for i, item in enumerate(strings_to_translate):
                # Формат: номер|контекст|source_текст
                # Используем | как разделитель, т.к. :: может быть в тексте
                source_escaped = item["source"].replace("\n", "\\n").replace("|", "\\|")
                context_escaped = item["context"].replace("|", "\\|")
                f.write(f"{i + 1}|{context_escaped}|{source_escaped}\n")

        print(
            f"Найдено и записано {len(strings_to_translate)} строк для перевода в {output_file_path}"
        )
        print(f"Файл соответствия сохранён в {id_file_path}")

    except ET.ParseError as e:
        print(f"Ошибка парсинга XML: {e}")
    except FileNotFoundError:
        print(f"Файл не найден: {ts_file_path}")
    except Exception as e:
        print(f"Произошла ошибка: {e}")


if __name__ == "__main__":
    # Определение путей относительно расположения скрипта
    script_dir = os.path.dirname(os.path.abspath(__file__))
    project_root = os.path.abspath(os.path.join(script_dir, "..", "..", ".."))

    # Путь к исходному .ts файлу
    input_ts_file = os.path.join(project_root, "i18n", "en_US_auto.ts")

    # Путь к выходным файлам
    output_txt_file = os.path.join(script_dir, "for_translation.txt")
    id_mapping_file = os.path.join(script_dir, "source_mapping.txt")

    extract_strings_for_translation(input_ts_file, output_txt_file, id_mapping_file)
