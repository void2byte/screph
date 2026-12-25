#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Main test file for running all tests.
"""

import unittest
import sys
import os

# Add the project path for importing modules
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

# Import the test suites
from tests.test_screen_capture import ScreenCaptureTests
from tests.test_voice_control import VoiceControlTests


def create_suite():
    """Creates a test suite."""
    suite = unittest.TestSuite()
    suite.addTest(unittest.makeSuite(ScreenCaptureTests))
    suite.addTest(unittest.makeSuite(VoiceControlTests))
    return suite


if __name__ == "__main__":
    runner = unittest.TextTestRunner()
    runner.run(create_suite())
