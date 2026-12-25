import json

import pytest
import requests

from auth_core.device_auth_client import DeviceAuthClient


@pytest.mark.parametrize(
    ("status", "payload", "error"),
    [
        (400, {"error": "authorization_pending"}, None),
        (200, {"access_token": "test-token"}, None),
        (200, {}, ValueError),
        (200, [], ValueError),
        (503, {"error": "backend unavailable"}, requests.HTTPError),
    ],
)
def test_device_poll_distinguishes_pending_from_invalid_response(monkeypatch, status, payload, error):
    response = requests.Response()
    response.status_code = status
    response._content = json.dumps(payload).encode()
    client = DeviceAuthClient("https://example.invalid", "test-client")
    monkeypatch.setattr(client.session, "post", lambda *args, **kwargs: response)
    try:
        if error is not None:
            with pytest.raises(error):
                client.poll_device_token("test-code")
        else:
            assert client.poll_device_token("test-code") == payload
    finally:
        client.session.close()
