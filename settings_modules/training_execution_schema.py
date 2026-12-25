"""Settings provider for local and external training execution targets."""

from __future__ import annotations

from settings_core import FallbackPolicy, SettingSpec, SettingsProvider, SettingsScope

OWNER = "training_execution"


def get_training_execution_provider() -> SettingsProvider:
    def spec(
        key: str,
        value_type: type,
        default,
        description: str,
        *,
        choices: tuple[object, ...] | None = None,
        validator=None,
    ) -> SettingSpec:
        return SettingSpec(
            key=key,
            value_type=value_type,
            default=default,
            choices=choices,
            validator=validator,
            scope=SettingsScope.USER,
            owner=OWNER,
            fallback_policy=FallbackPolicy.REPORT_AND_DEFAULT,
            description=description,
        )

    return SettingsProvider(
        owner=OWNER,
        specs=(
            spec(
                "training.execution.default_executor",
                str,
                "local",
                "Default image-training executor.",
                choices=("local", "ray"),
            ),
            spec(
                "training.execution.local_lifecycle",
                str,
                "detached",
                "Default ownership mode for the existing local supervisor.",
                choices=("detached", "attached"),
            ),
            spec(
                "training.execution.ray.dashboard_url",
                str,
                "http://127.0.0.1:8265",
                "Ray Dashboard Jobs API URL.",
            ),
            spec(
                "training.execution.ray.auth_token_path",
                str,
                "",
                "Local file containing the Ray Jobs bearer token.",
            ),
            spec(
                "training.execution.ray.local_exchange_root",
                str,
                "",
                "Local view of the shared immutable job/result exchange root.",
            ),
            spec(
                "training.execution.ray.cluster_exchange_root",
                str,
                "",
                "Ray-cluster view of the same shared exchange root.",
            ),
            spec(
                "training.execution.ray.storage_path",
                str,
                "",
                "Shared Ray Train storage path.",
            ),
            spec(
                "training.execution.ray.num_workers",
                int,
                2,
                "Default number of Ray classification workers.",
                validator=lambda value: 1 <= value <= 64,
            ),
            spec(
                "training.execution.ray.use_gpu",
                bool,
                True,
                "Reserve one GPU for each Ray classification worker.",
            ),
        ),
    )


__all__ = ["OWNER", "get_training_execution_provider"]
