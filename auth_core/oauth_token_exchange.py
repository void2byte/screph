"""Captured OAuth exchange parameters independent of mutable GUI login state."""

from dataclasses import dataclass, field
import logging
from typing import Any

import certifi

from .oauth_callback_parameters import OAuthCallbackError

logger = logging.getLogger(__name__)


@dataclass(frozen=True, repr=False)
class OAuthTokenExchange:
    token_endpoint: str
    client_id: str
    redirect_uri: str
    code: str = field(repr=False)
    code_verifier: str = field(repr=False)
    session: Any = field(repr=False)

    def __call__(self) -> dict:
        try:
            if not self.code_verifier:
                raise OAuthCallbackError("oauth_token_exchange_failed")
            if self.session is not None:
                token_data = self.session.fetch_token(
                    self.token_endpoint, code=self.code,
                    code_verifier=self.code_verifier, timeout=15,
                )
            else:
                import requests

                response = requests.post(
                    self.token_endpoint,
                    data={"grant_type": "authorization_code", "client_id": self.client_id,
                          "code": self.code, "redirect_uri": self.redirect_uri,
                          "code_verifier": self.code_verifier},
                    timeout=(5, 15), verify=certifi.where(),
                )
                response.raise_for_status()
                token_data = response.json()
            if not isinstance(token_data, dict):
                raise OAuthCallbackError("oauth_token_exchange_failed")
            return token_data
        except Exception:
            # Exception text/traceback can contain credentials or provider bodies.
            logger.error("OAuth token exchange failed: code=oauth_token_exchange_failed")
            raise OAuthCallbackError("oauth_token_exchange_failed") from None
