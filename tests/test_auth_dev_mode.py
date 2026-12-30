#!/usr/bin/env python
"""Authorization tests in development mode with a test token"""

import os
import sys
from pathlib import Path

# Add the root directory to the path
sys.path.insert(0, str(Path(__file__).parent.parent.absolute()))

from utils.runtime_mode import setup_environment_mode
from auth_core.auth_manager import ModernAuthManager
from settings_modules.settings_manager import SettingsManager


def test_dev_auth_with_test_token():
    """Authorization test in dev mode with a test token"""

    # Set a test token for testing
    os.environ["SCREPH_DEV_TEST_TOKEN"] = "dev-test-token"

    print("Setting up dev environment...")
    setup_environment_mode("dev", start_server=False)

    print("Creating auth manager...")
    auth_manager = ModernAuthManager(settings_manager=SettingsManager.instance())

    print("Testing get_access_token...")
    token = auth_manager.get_access_token()
    print(f"Token: {token[:20]}...")

    print("Testing is_logged_in...")
    logged_in = auth_manager.is_logged_in()
    print(f"Logged in: {logged_in}")

    print("Testing refresh_account...")
    account_data = auth_manager.refresh_account()
    print(f"Account data: {account_data}")

    # Clear the test token
    del os.environ["SCREPH_DEV_TEST_TOKEN"]


if __name__ == "__main__":
    test_dev_auth_with_test_token()
