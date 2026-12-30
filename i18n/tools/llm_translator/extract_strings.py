import os

from defusedxml import ElementTree as ET


def _escape_line(text):
    return text.replace("\\", "\\\\").replace("\n", "\\n")


def extract_strings_for_translation(ts_file_path, output_file_path, id_file_path):
    """
    Extracts untranslated strings from a .ts file and saves them to a text file.
    Also saves a file mapping each ID to its source text, so that translations can be inserted back reliably.

    Args:
        ts_file_path (str): Path to the input .ts file.
        output_file_path (str): Path to the output file for translation.
        id_file_path (str): Path to the file mapping ID -> source.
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
                    # Check whether the string needs translation
                    if (
                        translation is None
                        or translation.get("type") == "unfinished"
                        or not translation.text
                    ):
                        strings_to_translate.append((context_name_text, source.text))

        # Save the strings for translation (numbered text only)
        with open(output_file_path, "w", encoding="utf-8") as f:
            for i, (_, source) in enumerate(strings_to_translate, 1):
                f.write(f"{i}: {_escape_line(source)}\n")

        # Save the ID -> source mapping for reliable insertion
        with open(id_file_path, "w", encoding="utf-8") as f:
            for i, (context, source) in enumerate(strings_to_translate, 1):
                source_escaped = _escape_line(source).replace("|", "\\|")
                context_escaped = _escape_line(context).replace("|", "\\|")
                f.write(f"{i}|{context_escaped}|{source_escaped}\n")

        print(
            f"Found and wrote {len(strings_to_translate)} strings for translation to {output_file_path}"
        )
        print(f"Mapping file saved to {id_file_path}")

    except ET.ParseError as e:
        print(f"XML parsing error: {e}")
    except FileNotFoundError:
        print(f"File not found: {ts_file_path}")
    except Exception as e:
        print(f"An error occurred: {e}")


if __name__ == "__main__":
    # Resolve paths relative to the script location
    script_dir = os.path.dirname(os.path.abspath(__file__))
    project_root = os.path.abspath(os.path.join(script_dir, "..", "..", ".."))

    # Path to the source .ts file
    input_ts_file = os.path.join(project_root, "i18n", "en_US_auto.ts")

    # Paths to the output files
    output_txt_file = os.path.join(script_dir, "for_translation.txt")
    id_mapping_file = os.path.join(script_dir, "source_mapping.txt")

    extract_strings_for_translation(input_ts_file, output_txt_file, id_mapping_file)
