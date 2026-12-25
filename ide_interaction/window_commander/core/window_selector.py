#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""
Module for selecting Windows windows.
Combines window search and selection functionality for use in the application.
"""

import os
import sys
import logging

# Import the split modules
from .window_finder import WindowFinder
from ..ui.window_selector_dialog import WindowSelectorDialog


class WindowSelector:
    """
    Class for selecting Windows windows
    """

    def __init__(self, logger=None):
        """
        Window selector initialization

        Args:
            logger: Logger object
        """
        self.logger = logger or logging.getLogger(__name__)
        self.window_finder = WindowFinder(logger)

    def select_window(self):
        """
        Launching the window selection dialog

        Returns:
            dict: Information about the selected window, or None on cancel
        """
        self.logger.info("Starting window selection")
        self.logger.info("Launching the window selection dialog")

        # Create and show the window selection dialog
        dialog = WindowSelectorDialog(self.logger)
        try:
            if dialog.exec():
                selection = (dialog.selected_window_info, dialog.selected_target)
                dialog.selected_target = None  # Transfer the window-property lease.
                return selection
            return None
        finally:
            dialog.release_selection()
            dialog.deleteLater()

    def get_window_info(self, hwnd):
        """
        Getting information about a window by its handle

        Args:
            hwnd: Window handle

        Returns:
            dict: Window information, or None on error
        """
        return self.window_finder.get_window_info(hwnd)

    def get_window_at_point(self, x, y):
        """
        Getting a window by screen coordinates

        Args:
            x: X coordinate
            y: Y coordinate

        Returns:
            int: Window handle, or 0 on error
        """
        return self.window_finder.get_window_at_point(x, y)

    def window_exists(self, hwnd):
        """
        Checking the existence of a window by HWND

        Args:
            hwnd: Window handle

        Returns:
            bool: True if the window exists, otherwise False
        """
        return self.window_finder.window_exists(hwnd)
