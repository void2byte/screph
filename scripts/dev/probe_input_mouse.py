#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""
Testing the input emulation functions using InputEmulatorWrapper.
This script demonstrates the mouse control functions that were created,
with a pseudo-random distribution of clicks in a given area.

Test scenario:
1. Opens the Paint program
2. Performs 10 clicks in the given area (100, 100, 150, 150)
3. After each click returns the cursor to the center of the screen
4. Demonstrates natural mouse behavior with a pseudo-random distribution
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
    click_in_area,
    move_to_area,
)
from screph_input.input_devices.desktop import (  # noqa: E501
    list_monitors,
)

# Logging setup
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)],
)
logger = logging.getLogger("TestInputEmulation")


def get_screen_size():
    """Use the primary physical display for this explicit laboratory demo."""
    display = next(item for item in list_monitors() if item["is_primary"])
    return display["width"], display["height"]


def open_paint():
    """Opens the Paint program"""
    logger.info("Starting the Paint program...")
    try:
        subprocess.Popen("mspaint.exe")
        # Give the program time to start
        time.sleep(2)
        logger.info("The Paint program started successfully")
        return True
    except Exception as e:
        logger.error(f"Error while starting Paint: {e}")
        return False


def test_clicks_in_area():
    """
    Performs test clicks in the given area and returns to the center of the screen.
    Repeats the process 10 times.
    """
    # Get the screen dimensions
    screen_width, screen_height = get_screen_size()
    center_x, center_y = screen_width // 2, screen_height // 2

    # Area for clicks
    click_area = (150, 150, 200, 200)

    logger.info(f"Screen dimensions: {screen_width}x{screen_height}")
    logger.info(f"Screen center: ({center_x}, {center_y})")
    logger.info(f"Area for clicks: {click_area}")

    # Give the user time to get ready
    logger.info("Testing will start in 3 seconds...")
    time.sleep(3)

    # Move to the center of the screen before starting the test
    center_area = (center_x - 5, center_y - 5, 10, 10)
    move_to_area(center_area)
    time.sleep(1)

    try:
        # Run 10 test cycles
        for i in range(10):
            logger.info(f"Test cycle {i+1}/10")

            # Click in the given area
            logger.info(f"Click in area {click_area}")
            click_point = click_in_area(
                click_area, button="left", pause_before=0.1, pause_after=0.1
            )
            logger.info(f"Click performed at point {click_point}")

            # Return to the center of the screen
            logger.info(f"Returning to the center of the screen ({center_x}, {center_y})")
            move_to_area(center_area)

            # A short pause between cycles
            time.sleep(0.1)

        logger.info("All tests completed successfully!")

    except Exception as e:
        logger.error(f"Error while running the tests: {e}")

    logger.info("Testing finished")


def run_all_tests():
    """Run all tests"""
    logger.info("Starting to test the input emulation functions")

    # Open Paint
    if open_paint():
        # Give Paint time to load fully
        time.sleep(1)

        # Testing clicks in the area
        test_clicks_in_area()
    else:
        logger.error("Failed to start Paint. Testing canceled.")


if __name__ == "__main__":
    run_all_tests()
