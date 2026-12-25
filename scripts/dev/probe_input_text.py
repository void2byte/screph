#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""
A shortened script for testing text input using functions from keyboard_operations.py.
Opens Notepad and tests various kinds of text input and key combinations.
"""

import subprocess
import time
import logging
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from screph_input.input_controller import (  # noqa: E501
    press_hotkey,
    press_key,
    type_text,
)
# Logging setup
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)],
)
logger = logging.getLogger("TextInputTest")


def test_text_input():
    """
    Tests text input in Notepad with a shortened set of tests
    """
    logger.info("Starting the text input test")

    try:
        # Open Notepad with subprocess
        logger.info("Starting Notepad")
        notepad_process = subprocess.Popen(["notepad.exe"])

        # Give Notepad time to open
        time.sleep(1.5)

        # Test 1: Typing simple text character by character
        logger.info("Test 1: Typing simple text")
        test_text = "12This is a test"
        type_text(test_text)

        # Test 2: Select all and copy
        logger.info("Test 2: Key combination Ctrl+A (select all)")
        press_hotkey("ctrl", "a")
        time.sleep(0.3)

        logger.info("Test 3: Key combination Ctrl+C (copy)")
        press_hotkey("ctrl", "c")
        time.sleep(0.3)

        # Test 4: Typing simple text character by character
        logger.info("Test 4: Typing simple text")
        test_text = "Before paste. "
        type_text(test_text)
        press_key("f5")

        logger.info("Test 5: Key combination Ctrl+V (paste)")
        press_hotkey("ctrl", "v")
        time.sleep(0.3)

        # Move to a new line
        press_key("\r")

        # Test 7: Undo the last action
        logger.info("Test 7: Key combination Ctrl+Z (undo)")
        press_hotkey("ctrl", "z")
        time.sleep(0.3)

        # Test 8: Closing the window
        logger.info("Test 8: Key combination Alt+F4 (close)")
        press_hotkey("alt", "f4")
        time.sleep(0.5)

        logger.info("Text input test finished successfully")

    except Exception as e:
        logger.error(f"Error during testing: {str(e)}")

        # Close Notepad if it was started
        try:
            if "notepad_process" in locals():
                notepad_process.terminate()
        except Exception:
            pass


if __name__ == "__main__":
    test_text_input()
