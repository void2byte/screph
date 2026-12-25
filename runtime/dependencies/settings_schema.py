"""Settings provider for runtime dependency policy."""

from __future__ import annotations

from settings_core import (
    FallbackPolicy,
    SettingSpec,
    SettingsProvider,
    SettingsScope,
)
from utils.app_version import load_version_info
from utils.release_endpoints import DEFAULT_ML_RUNTIME_PACK_PUBLICATION_URL

from .manifest import DEFAULT_POLICY, default_runtime_dependency_manifest


OWNER = "runtime_dependencies"


def _default_components() -> dict[str, dict[str, object]]:
    return default_runtime_dependency_manifest().default_component_settings()


def get_runtime_dependencies_provider() -> SettingsProvider:
    version_info = load_version_info()
    return SettingsProvider(
        owner=OWNER,
        specs=(
            SettingSpec(
                key="runtime_dependencies.default_install_root",
                value_type=str,
                default="deps",
                scope=SettingsScope.USER,
                owner=OWNER,
                fallback_policy=FallbackPolicy.REPORT_AND_DEFAULT,
                description="Default root for locally managed runtime dependencies.",
            ),
            SettingSpec(
                key="runtime_dependencies.default_policy",
                value_type=str,
                default=DEFAULT_POLICY,
                choices=(DEFAULT_POLICY,),
                scope=SettingsScope.USER,
                owner=OWNER,
                fallback_policy=FallbackPolicy.REPORT_AND_DEFAULT,
                description="Default dependency source policy.",
            ),
            SettingSpec(
                key="runtime_dependencies.advanced_mode_enabled",
                value_type=bool,
                default=False,
                scope=SettingsScope.USER,
                owner=OWNER,
                fallback_policy=FallbackPolicy.REPORT_AND_DEFAULT,
                description="Show advanced dependency source and install controls.",
            ),
            SettingSpec(
                key="runtime_dependencies.ml_runtime_pack_download_url",
                value_type=str,
                default=(
                    version_info.runtime_dependency_publication_url
                    or DEFAULT_ML_RUNTIME_PACK_PUBLICATION_URL
                ),
                scope=SettingsScope.USER,
                owner=OWNER,
                fallback_policy=FallbackPolicy.REPORT_AND_DEFAULT,
                description=(
                    "Signed HTTPS URL for the external ML runtime pack zip or "
                    "publication.json channel pointer."
                ),
            ),
            SettingSpec(
                key="runtime_dependencies.ml_runtime_pack_expected_signer_thumbprint",
                value_type=str,
                default=version_info.ml_runtime_pack_expected_signer_thumbprint,
                scope=SettingsScope.USER,
                owner=OWNER,
                fallback_policy=FallbackPolicy.REPORT_AND_DEFAULT,
                description="Expected signer thumbprint for downloaded ML runtime packs.",
            ),
            SettingSpec(
                key="runtime_dependencies.ml_runtime_pack_require_trusted_chain",
                value_type=bool,
                default=version_info.ml_runtime_pack_require_trusted_chain,
                scope=SettingsScope.USER,
                owner=OWNER,
                fallback_policy=FallbackPolicy.REPORT_AND_DEFAULT,
                description="Require a trusted certificate chain for downloaded ML packs.",
            ),
            SettingSpec(
                key="runtime_dependencies.components",
                value_type=dict,
                default_factory=_default_components,
                scope=SettingsScope.USER,
                owner=OWNER,
                fallback_policy=FallbackPolicy.REPORT_AND_DEFAULT,
                description="Per-component runtime dependency source policy.",
            ),
        ),
    )
