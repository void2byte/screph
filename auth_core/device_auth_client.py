import requests
import certifi
from typing import Dict, Any, Optional


class DeviceAuthClient:
    def __init__(self, base_url: str, client_id: str, verify: Optional[str | bool] = None):
        self.base_url = base_url.rstrip('/')
        self.client_id = client_id
        # TLS verification setting: by default use the certifi CA bundle
        self.verify = certifi.where() if verify is None else verify
        # Session for connection reuse and a single verify setting
        self.session = requests.Session()
        self.session.verify = self.verify
        # Current device flow state
        self.device_code: Optional[str] = None

    def start_device_authorization(self, scope: str = "") -> Dict[str, Any]:
        url = f"{self.base_url}/api/user_management/device/authorize/"
        with self.session.post(url, json={
            "client_id": self.client_id,
            "scope": scope,
        }, timeout=10) as resp:
            resp.raise_for_status()
            data = resp.json()
        if not isinstance(data, dict) or not isinstance(data.get("device_code"), str) or not data["device_code"]:
            raise ValueError("Device authorization response has no device_code")
        # Save device_code for subsequent polling
        self.device_code = data.get("device_code")
        return data

    def poll_device_token(self, device_code: str) -> Dict[str, Any]:
        url = f"{self.base_url}/api/user_management/device/token/"
        with self.session.post(url, json={
            "device_code": device_code,
        }, timeout=10) as resp:
            data = resp.json()
            if not isinstance(data, dict):
                raise ValueError("Device token response must be an object")
            if resp.status_code == 400 and data.get("error"):
                return data
            resp.raise_for_status()
            if not data.get("access_token"):
                raise ValueError("Device token response has no access_token")
            return data

    # One poll for the current device flow.
    def poll_token(self) -> Dict[str, Any]:
        if not self.device_code:
            return {"error": "invalid_request", "error_description": "device_code is not set"}
        return self.poll_device_token(self.device_code)
