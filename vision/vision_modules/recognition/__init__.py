#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""
User interface element recognition module.
Provides classes for detecting and recognizing UI elements on the screen.
"""

import logging
from pathlib import Path

# Logging setup
logger = logging.getLogger(__name__)

# Import of the main components
try:
    from .yolo_detector import YOLODetector
    from .ui_detector import UIElementDetector
except ImportError as e:
    logger.warning(f"Failed to import some components: {e}")

# Definition of the public API
__all__ = ["YOLODetector", "UIElementDetector"]

# Path to the models directory
MODELS_DIR = Path(__file__).parent / "models"
MODELS_DIR.mkdir(exist_ok=True, parents=True)
