"""Explicit Responses provider configuration, separate from Codex permissions."""

from dataclasses import dataclass, field

from .policy import base_launch_config


@dataclass(frozen=True)
class CodexProvider:
    base_url: str
    credential_revision: str
    api_key: str = field(default="", repr=False, compare=False)
    name: str = field(default="opencodex", init=False)

    def launch_config(self):
        config = {key: value for key, value in base_launch_config().items() if key != "forced_login_method"}
        prefix = f"model_providers.{self.name}."
        config.update({"model_provider": self.name,
                       prefix + "name": "OpenCodex",
                       prefix + "base_url": self.base_url,
                       prefix + "wire_api": "responses",
                       prefix + "requires_openai_auth": False,
                       prefix + "supports_websockets": False})
        if self.api_key:
            # The credential is inherited by the owned child, never a CLI argument.
            config[prefix + "env_key"] = "SCREPH_OPENCODEX_API_KEY"
        return config

    def environment(self):
        return {"SCREPH_OPENCODEX_API_KEY": self.api_key} if self.api_key else {}

    def identity(self):
        return [self.name, self.base_url, self.credential_revision, bool(self.api_key)]
