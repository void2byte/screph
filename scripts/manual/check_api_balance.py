#!/usr/bin/env python3
"""Manual check of the health/profile API; not part of pytest."""

import requests
import json

# Server URL
BASE_URL = "https://screph.com"


def check_health():
    """Running the health check"""
    url = f"{BASE_URL}/api/v1/health/"
    try:
        response = requests.get(url, timeout=15)
        print(f"Health check: {response.status_code}")
        print(f"Response: {response.json()}")
        return response.status_code == 200
    except Exception as e:
        print(f"Health check failed: {e}")
        return False


def check_balance_with_token(token):
    """Checking the balance with a token"""
    url = f"{BASE_URL}/api/v1/profile/"
    headers = {"Authorization": f"Token {token}", "Content-Type": "application/json"}

    try:
        response = requests.get(url, headers=headers, timeout=15)
        print(f"Balance API: {response.status_code}")
        if response.status_code == 200:
            data = response.json()
            print(f"Response: {json.dumps(data, indent=2, ensure_ascii=False)}")
            return data
        else:
            print(f"Error response: {response.text}")
            return None
    except Exception as e:
        print(f"Balance API failed: {e}")
        return None


def main():
    print("=== API Balance Test ===")

    # health check
    if not check_health():
        print("❌ The API is unavailable")
        return

    # Testing with a token (it will have to be replaced with a real one)
    token = input("Введите токен пользователя: ").strip()
    if token:
        print(f"\n=== Testing with token: {token[:10]}... ===")
        balance_data = check_balance_with_token(token)
        if balance_data:
            print("✅ The API works correctly")
        else:
            print("❌ The API returns an error")
    else:
        print("No token entered, skipping the balance test")


if __name__ == "__main__":
    main()
