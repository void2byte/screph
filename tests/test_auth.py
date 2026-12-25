import os


def main() -> None:
    """Run the local authentication probe explicitly, never during collection."""

    import requests

    os.environ.setdefault("SCREPH_DEV_TEST_TOKEN", "dev-test-token")
    token = os.environ["SCREPH_DEV_TEST_TOKEN"]
    print("Testing token...")
    headers = {"Authorization": f"Bearer {token}"}
    response = requests.get(
        "https://127.0.0.1:8000/api/v1/profile/",
        headers=headers,
        verify=False,
        timeout=5,
    )
    print(f"Profile request status: {response.status_code}")
    if response.status_code == 200:
        data = response.json()
        print("Success!")
        print(f'User: {data.get("user", {}).get("username", "unknown")}')
        print(f'Balance: {data.get("total_minutes_remaining", 0)} minutes')
    else:
        print(f"Error: {response.text}")


if __name__ == "__main__":
    main()
