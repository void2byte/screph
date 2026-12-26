import os


def main() -> None:
    """Run the local authentication probe explicitly, never during collection."""

    import requests

    # For a local test CA, configure REQUESTS_CA_BUNDLE before running this probe.
    token = os.environ["SCREPH_DEV_TEST_TOKEN"]
    print("Testing token...")
    headers = {"Authorization": f"Bearer {token}"}
    response = requests.get(
        "https://127.0.0.1:8000/api/v1/profile/",
        headers=headers,
        allow_redirects=False,
        timeout=5,
    )
    print(f"Profile request status: {response.status_code}")
    if response.status_code == 200:
        data = response.json()
        print("Success!")
        print(f'User: {data.get("user", {}).get("username", "unknown")}')
        print(f'Balance: {data.get("total_minutes_remaining", 0)} minutes')
    else:
        response.raise_for_status()


def test_probe_checks_tls_and_declines_redirects(monkeypatch):
    from types import SimpleNamespace
    import requests

    def get(url, **kwargs):
        assert url.startswith("https://127.0.0.1:")
        assert kwargs.get("verify", True) is True
        assert kwargs["allow_redirects"] is False
        return SimpleNamespace(status_code=200, json=lambda: {})

    monkeypatch.setenv("SCREPH_DEV_TEST_TOKEN", "local-probe")
    monkeypatch.setattr(requests, "get", get)
    main()


if __name__ == "__main__":
    main()
