"""Strict module-owned ROS preference and persistence contracts."""

from dataclasses import replace

import pytest

from ros_integration.settings_schema import RosConfig, get_ros_provider, read_config
from settings_core import InMemorySettingsStore, SettingsRegistry, SettingsService, SettingsValidationError


def settings_service():
    registry = SettingsRegistry()
    registry.register_provider(get_ros_provider())
    return SettingsService(registry, InMemorySettingsStore())


class Reader:
    def __init__(self, values):
        self.values = values

    def get_setting(self, key, default):
        return self.values.get(key, default)


def test_provider_defaults_and_dotted_payload_have_one_owner():
    provider = get_ros_provider()
    config = read_config(None)
    assert config == RosConfig()
    assert provider.owner == "ros_integration"
    assert config.mode == "codegen"
    assert len(provider.specs) == len(vars(config))
    assert all(spec.owner == provider.owner and spec.fallback_policy == "fail_closed" for spec in provider.specs)
    assert set(config.settings_payload()) == {spec.key for spec in provider.specs}
    assert all(spec.validate(spec.default_value()) == spec.default_value() for spec in provider.specs)


@pytest.mark.parametrize("values", [
    {"mode": "invalid"}, {"domain_id": -1}, {"domain_id": 233}, {"domain_id": True},
    {"input_topic": "camera"}, {"input_topic": "/camera//image"},
    {"image_topic": "/42image"}, {"result_topic": "/result with spaces"},
    {"qos": "automatic"}, {"python_executable": "python\x00.exe"},
    {"project_path": "file\nproject"}, {"subject_id": "object\r"},
    {"code_subject_id": "method:x"}, {"code_subject_id": "run:"},
    {"screph_executable": "Screph\n--project"}, {"screph_arguments": "--unsafe"},
    {"screph_arguments": ["bad\nargument"]}, {"screph_arguments": [""]},
    {"screph_arguments": [True]}, {"screph_arguments": ["x"] * 33},
])
def test_config_rejects_invalid_values(values):
    with pytest.raises(SettingsValidationError):
        replace(RosConfig(), **values)


def test_read_config_rejects_corrupt_saved_value_instead_of_fallback():
    with pytest.raises(SettingsValidationError):
        read_config(Reader({"ros_integration.mode": "corrupt"}))
    with pytest.raises(SettingsValidationError):
        read_config(Reader({"ros_integration.domain_id": True}))


def test_settings_round_trip_preserves_launch_configuration():
    service = settings_service()
    config = RosConfig(mode="live", python_executable="C:/ROS/python.exe", domain_id=42,
                       project_path="C:/projects/scene.screph", subject_id="target", code_subject_id="run:saved-1",
                       screph_executable="C:/apps/Screph.exe", screph_arguments=["--project", "C:/projects/test.json"])
    service.update(config.settings_payload())
    assert read_config(Reader({key: service.get(key) for key in config.settings_payload()})) == config
    # A real settings service reads registered dotted keys rather than nested dict lookup.
    assert service.get("ros_integration.mode") == "live"
    assert service.get("ros_integration.python_executable") == "C:/ROS/python.exe"
    payload = service.get_all(redact=True)
    assert payload["ros_integration"] == vars(config)


def test_settings_service_invalid_update_is_atomic():
    service = settings_service()
    with pytest.raises(SettingsValidationError):
        service.update({"ros_integration.mode": "live", "ros_integration.domain_id": 233})
    assert service.get("ros_integration.mode") == "codegen"


def test_author_launch_export_enforces_utf8_and_serialized_reader_budgets():
    from ros_integration.author_launch import author_launch_profile

    with pytest.raises(SettingsValidationError):
        RosConfig(screph_arguments=["я" * 4096] * 3)
    with pytest.raises(ValueError, match="size limit"):
        author_launch_profile(RosConfig(screph_arguments=["\x01" * 4096] * 4))
