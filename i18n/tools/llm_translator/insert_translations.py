import os
import re
from xml.etree.ElementTree import SubElement

from defusedxml import ElementTree as ET


def _unescape_line(text):
    return re.sub(r"\\([\\n|])", lambda m: "\n" if m[1] == "n" else m[1], text)


def load_source_mapping(mapping_file_path):
    """
    Loads the ID -> source mapping file.
    Returns a dictionary {number: {'context': str, 'source': str}}.
    """
    mapping = {}
    try:
        with open(mapping_file_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.rstrip("\n")
                if not line:
                    continue
                # Format: number|context|source_text
                # Only an unescaped pipe ends the context.
                match = re.fullmatch(r"(\d+)\|((?:\\.|[^\\|])*)\|(.*)", line)
                if match:
                    mapping[int(match[1])] = {
                        "context": _unescape_line(match[2]),
                        "source": _unescape_line(match[3]),
                    }
    except FileNotFoundError:
        print(f"Mapping file not found: {mapping_file_path}")
    except Exception as e:
        print(f"Error reading the mapping file: {e}")
    return mapping


def load_translations(translated_file_path):
    """
    Loads translations from a file.
    Returns a dictionary {number: translation}.
    """
    translations = {}
    try:
        with open(translated_file_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.rstrip("\n")
                if not line:
                    continue
                match = re.fullmatch(r"(\d+): (.*)", line)
                if match:
                    index = int(match.group(1))
                    translations[index] = _unescape_line(match[2])
    except FileNotFoundError:
        print(f"Translation file not found: {translated_file_path}")
    except Exception as e:
        print(f"Error reading the translation file: {e}")
    return translations


def insert_translations_from_file(
    ts_file_path, translated_file_path, mapping_file_path
):
    """
    Inserts translated strings from a text file into a .ts file, using
    the mapping file to match them reliably.

    Args:
        ts_file_path (str): Path to the .ts file to update.
        translated_file_path (str): Path to the file with translations.
        mapping_file_path (str): Path to the mapping file source_mapping.txt.
    """
    # Load the mapping and the translations
    source_mapping = load_source_mapping(mapping_file_path)
    if not source_mapping:
        print("Failed to load the mapping file. Aborting.")
        return

    translations = load_translations(translated_file_path)
    if not translations:
        print("The translation file is empty or has an invalid format.")
        return

    try:
        tree = ET.parse(ts_file_path)
        root = tree.getroot()

        # Create a lookup dictionary: (context, source) -> translation_text
        lookup = {}
        for num, trans_text in translations.items():
            if num in source_mapping:
                ctx = source_mapping[num]["context"]
                src = source_mapping[num]["source"]
                lookup[(ctx, src)] = trans_text

        updated_count = 0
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

                key = (context_name_text, source.text)

                if key in lookup:
                    trans_text = lookup[key]

                    if translation is not None:
                        # Check whether an update is needed
                        if (
                            translation.get("type") == "unfinished"
                            or not translation.text
                        ):
                            translation.text = trans_text
                            if "type" in translation.attrib:
                                del translation.attrib["type"]
                            updated_count += 1
                        else:
                            # Already translated, skip
                            skipped_count += 1
                    else:
                        # Create the translation tag if it is missing
                        translation = SubElement(message, "translation")
                        translation.text = trans_text
                        updated_count += 1

        # Save the changes
        tree.write(ts_file_path, encoding="utf-8", xml_declaration=True)
        print(f"Translations inserted successfully. File {ts_file_path} is updated.")
        print(f"  Updated: {updated_count}")
        print(f"  Skipped (already translated): {skipped_count}")
        print(f"  Translations in the file: {len(translations)}")

    except FileNotFoundError as e:
        print(f"File not found: {e.filename}")
    except ET.ParseError as e:
        print(f"XML parsing error: {e}")
    except Exception as e:
        print(f"An error occurred: {e}")


if __name__ == "__main__":
    script_dir = os.path.dirname(os.path.abspath(__file__))
    project_root = os.path.abspath(os.path.join(script_dir, "..", "..", ".."))

    # Paths to the files
    ts_file_to_update = os.path.join(project_root, "i18n", "en_US_auto.ts")
    translated_txt_file = os.path.join(script_dir, "translated.txt")
    mapping_file = os.path.join(script_dir, "source_mapping.txt")

    # Check that the required files exist
    if not os.path.exists(translated_txt_file):
        print(f"Translation file not found: {translated_txt_file}")
        print("Please create it and add the translations.")
    elif not os.path.exists(mapping_file):
        print(f"Mapping file not found: {mapping_file}")
        print(
            "Please run extract_strings.py first to create the mapping file."
        )
    else:
        insert_translations_from_file(
            ts_file_to_update, translated_txt_file, mapping_file
        )
