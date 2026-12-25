#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""
Testing different methods of sending text to a window without activation.
Various approaches using WinAPI.
"""

import os
import sys
import json
import time
import ctypes
import pyperclip
from ide_interaction.runtime_paths import get_trae_config_file

# Windows constants for messages
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_MOUSEMOVE = 0x0200
WM_CHAR = 0x0102
WM_SETTEXT = 0x000C

# Flags for mouse buttons
MK_LBUTTON = 0x0001

# Load the Windows API functions
user32 = ctypes.WinDLL("user32")

# Path to the configuration file
CONFIG_FILE = str(get_trae_config_file())


def _load_window_info():
    """Loads information about the selected window from the configuration file"""
    try:
        if not os.path.exists(CONFIG_FILE):
            print(f"Configuration file not found: {CONFIG_FILE}")
            return None

        with open(CONFIG_FILE, "r") as f:
            config = json.load(f)

        print(
            f"Loaded window information: {config.get('title', 'Unknown window')} (HWND: {config.get('hwnd', 'Unknown')})"
        )
        return config

    except Exception as e:
        print(f"Error while loading the configuration: {str(e)}")
        return None


def check_window_exists(hwnd):
    """Checks the existence of a window by hwnd"""
    try:
        user32 = ctypes.WinDLL("user32")
        if user32.IsWindow(hwnd):
            print(f"The window with HWND {hwnd} exists")
            return True
        else:
            print(f"The window with HWND {hwnd} does not exist")
            return False
    except Exception as e:
        print(f"Error while checking the window existence: {str(e)}")
        return False


def _send_text(hwnd, text):
    """Sends text character by character through WM_CHAR"""
    WM_CHAR = 0x0102
    success = True

    for char in text:
        char_code = ord(char)
        result = user32.SendMessageW(hwnd, WM_CHAR, char_code, 0)
        if result == 0:
            success = False
            print(f"Error while sending the character '{char}'")
        time.sleep(0.01)

    print(
        f"WM_CHAR method: text {'sent successfully' if success else 'sent with errors'}"
    )
    return success


def _click_at_position(hwnd, x, y):
    """Sends a click to the given position of the window"""
    try:
        user32 = ctypes.WinDLL("user32")

        # Convert the coordinates to the lParam format (low 16 bits - x, high - y)
        lParam = (y << 16) | (x & 0xFFFF)

        print(f"Sending a click to coordinates ({x}, {y}) of the window with HWND {hwnd}")

        # Send the mouse move message
        user32.PostMessageW(hwnd, WM_MOUSEMOVE, 0, lParam)
        time.sleep(0.05)

        # Send the mouse button press message
        result_down = user32.PostMessageW(hwnd, WM_LBUTTONDOWN, MK_LBUTTON, lParam)
        time.sleep(0.1)

        # Send the mouse button release message
        result_up = user32.PostMessageW(hwnd, WM_LBUTTONUP, 0, lParam)

        if result_down and result_up:
            print("Click event sent successfully")
            return True
        else:
            print(f"Error sending the event: down={result_down}, up={result_up}")
            return False

    except Exception as e:
        print(f"Error while sending the click: {str(e)}")
        return False


def send_text_LLM(hwnd, text):
    # check that the window exists
    if not check_window_exists(hwnd):
        print(f"The window with HWND {hwnd} does not exist")
        return False

    try:

        _click_at_position(hwnd, 1600, 950)

        print("\n2. WM_CHAR method")
        _send_text(hwnd, text)
        time.sleep(1)
    except Exception as e:
        print(f"Error while sending the text: {str(e)}")
