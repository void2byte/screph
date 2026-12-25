from pathlib import Path

import pytest

from utils import app_version, update_service


def _write_installer_layout(root: Path, version: str) -> None:
    layout = root / f"ScrephInstaller_{version}"
    layout.mkdir()
    (layout / f"ScrephInstaller_{version}.exe").write_text("", encoding="utf-8")


def test_normalize_update_version_uses_only_major_and_minor():
    assert app_version.normalize_update_version("1.6.0") == "1.6"
    assert app_version.normalize_update_version("1.6.9") == "1.6"
    assert app_version.normalize_update_version("2.0") == "2.0"


@pytest.mark.parametrize("payload", [b"[]", b"\xff", b" " * (1024 * 1024 + 1)],
                         ids=["non_object", "invalid_encoding", "too_large"])
def test_malformed_version_metadata_has_the_same_recovery_as_unreadable_file(monkeypatch, tmp_path, payload):
    path = tmp_path / "version.json"
    path.write_bytes(payload)
    monkeypatch.setattr(app_version, "resolve_version_file_path", lambda: path)
    monkeypatch.setenv("SCREPH_VERSION", "9.8.7")
    assert app_version.load_version_info().version == "9.8.7"


def test_validate_release_version_rejects_non_numeric_input():
    assert app_version.validate_release_version("1.0.9") == "1.0.9"
    assert app_version.validate_release_version("1.0.9.1") == "1.0.9.1"

    with pytest.raises(ValueError, match="Invalid release version"):
        app_version.validate_release_version("1.0.9ё")

    with pytest.raises(ValueError, match="Invalid release version"):
        app_version.validate_release_version("1.0")


def test_resolve_next_build_version_increments_current_version_without_artifacts(
    tmp_path,
):
    resolved = app_version.resolve_next_build_version("1.6.11", tmp_path)

    assert resolved == "1.6.12"


def test_resolve_next_build_version_avoids_existing_installer_version(tmp_path):
    _write_installer_layout(tmp_path, "1.6.0")
    _write_installer_layout(tmp_path, "1.6.1")
    _write_installer_layout(tmp_path, "1.7.0")

    resolved = app_version.resolve_next_build_version("1.6.0", tmp_path)

    assert resolved == "1.6.2"


def test_resolve_next_build_version_increments_last_of_four_segments(tmp_path):
    _write_installer_layout(tmp_path, "1.6.3.8")

    resolved = app_version.resolve_next_build_version("1.6.3.7", tmp_path)

    assert resolved == "1.6.3.9"


def test_latest_local_build_version_uses_newest_installer_or_compiled_bundle(tmp_path):
    installer_dir = tmp_path / ".build" / "installer"
    installer_dir.mkdir(parents=True)
    _write_installer_layout(installer_dir, "0.3.35")
    _write_installer_layout(installer_dir, "0.3.34")
    bundle_dir = tmp_path / "main.dist"
    bundle_dir.mkdir()
    (bundle_dir / "screph.exe").write_bytes(b"")
    (bundle_dir / "version.json").write_text('{"version": "0.3.36"}', encoding="utf-8")

    assert app_version.latest_local_build_version(tmp_path) == "0.3.36"
    assert app_version.resolve_next_build_version("0.3.36", installer_dir) == "0.3.37"

    (bundle_dir / "version.json").write_text('{"version": "invalid"}', encoding="utf-8")
    assert app_version.latest_local_build_version(tmp_path) == "0.3.35"


def test_is_version_newer_compares_release_version_for_updates():
    assert update_service.is_version_newer("1.7", "1.6") is True
    assert (
        update_service.is_version_newer(
            app_version.normalize_update_version("1.6.9"),
            app_version.normalize_update_version("1.6.1"),
        )
        is False
    )


def test_load_version_info_uses_explicit_version_file(tmp_path, monkeypatch):
    version_file = tmp_path / "version.json"
    version_file.write_text(
        "\n".join(
            [
                "{",
                '  "product": "Screph",',
                '  "publisher": "Screph",',
                '  "version": "9.9.9",',
                '  "channel": "beta",',
                '  "update_repository_url": "https://example.test/updates/",',
                '  "runtime_dependency_publication_url": "https://example.test/runtime/latest/publication.json",',
                '  "ml_runtime_pack_expected_signer_thumbprint": "ABC",',
                '  "ml_runtime_pack_require_trusted_chain": false',
                "}",
            ]
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("SCREPH_VERSION_FILE", str(version_file))

    info = app_version.load_version_info()

    assert info.version == "9.9.9"
    assert info.channel == "beta"
    assert info.update_repository_url == "https://example.test/updates/"
    assert (
        info.runtime_dependency_publication_url
        == "https://example.test/runtime/latest/publication.json"
    )
    assert info.ml_runtime_pack_expected_signer_thumbprint == "ABC"
    assert info.ml_runtime_pack_require_trusted_chain is False


def test_load_version_info_falls_back_to_environment(monkeypatch):
    monkeypatch.setattr(app_version, "resolve_version_file_path", lambda: None)
    monkeypatch.setenv("SCREPH_VERSION", "2.3.4")
    monkeypatch.setenv("SCREPH_UPDATE_CHANNEL", "stable")
    monkeypatch.setenv("SCREPH_UPDATE_REPOSITORY_URL", "https://example.test/fallback/")
    monkeypatch.setenv(
        "SCREPH_ML_RUNTIME_PACK_URL",
        "https://example.test/runtime/latest/publication.json",
    )
    monkeypatch.setenv("SCREPH_ML_RUNTIME_PACK_EXPECTED_SIGNER_THUMBPRINT", "DEF")
    monkeypatch.setenv("SCREPH_ML_RUNTIME_PACK_REQUIRE_TRUSTED_CHAIN", "0")

    info = app_version.load_version_info()

    assert info.version == "2.3.4"
    assert info.channel == "stable"
    assert info.update_repository_url == "https://example.test/fallback/"
    assert (
        info.runtime_dependency_publication_url
        == "https://example.test/runtime/latest/publication.json"
    )
    assert info.ml_runtime_pack_expected_signer_thumbprint == "DEF"
    assert info.ml_runtime_pack_require_trusted_chain is False


def test_open_update_manager_uses_verified_launcher(monkeypatch):
    tool_path = Path("C:/Screph/MaintenanceTool.exe")
    recorded = []
    monkeypatch.setattr(update_service, "find_maintenance_tool", lambda: tool_path)
    monkeypatch.setattr(
        update_service, "launch_maintenance_tool",
        lambda path, arguments: recorded.append((path, arguments)) or (False, "startup failed"),
    )
    assert update_service.open_update_manager() == (False, "startup failed")
    assert recorded == [(tool_path, [update_service.START_UPDATER_ARGUMENT])]


def test_check_for_updates_detects_component_only_update_from_components_xml(
    monkeypatch, tmp_path
):
    components_xml = tmp_path / "components.xml"
    components_xml.write_text(
        """<Packages>
    <Package>
        <Name>com.screph.boteye.app.core</Name>
        <Title>Screph App Core</Title>
        <Version>1.7.13</Version>
    </Package>
    <Package>
        <Name>com.screph.boteye.app.pro_agent</Name>
        <Title>Screph Pro Agent</Title>
        <Version>1.7.13</Version>
    </Package>
</Packages>""",
        encoding="utf-8",
    )
    updates_xml = """<Updates>
    <PackageUpdate>
        <Name>com.screph.boteye.app.core</Name>
        <DisplayName>Screph App Core</DisplayName>
        <Version>1.7.13</Version>
    </PackageUpdate>
    <PackageUpdate>
        <Name>com.screph.boteye.app.pro_agent</Name>
        <DisplayName>Screph Pro Agent</DisplayName>
        <Version>1.7.13.1</Version>
    </PackageUpdate>
</Updates>"""

    monkeypatch.setattr(
        update_service,
        "get_update_manager_state",
        lambda: update_service.UpdateManagerState(
            version="1.7.13",
            channel="stable",
            update_repository_url="https://example.test/updates/",
            maintenance_tool_path=Path("C:/Screph/uninstall.exe"),
        ),
    )
    monkeypatch.setattr(update_service, "resolve_components_file_path", lambda: components_xml)
    monkeypatch.setattr(
        update_service,
        "_fetch_updates_xml_payload",
        lambda updates_xml_url, current_version, timeout_sec: updates_xml.encode("utf-8"),
    )

    result = update_service.check_for_updates()

    assert result.checked_successfully is True
    assert result.is_update_available is True
    assert result.package_name == "com.screph.boteye.app.pro_agent"
    assert result.package_title == "Screph Pro Agent"
    assert result.current_version == "1.7.13"
    assert result.latest_version == "1.7.13.1"
    assert len(result.available_updates) == 1
    assert result.prompt_token == "com.screph.boteye.app.pro_agent=1.7.13.1"


def test_check_for_updates_falls_back_to_primary_package_when_components_xml_missing(
    monkeypatch,
):
    updates_xml = """<Updates>
    <PackageUpdate>
        <Name>com.screph.boteye</Name>
        <DisplayName>Screph Application</DisplayName>
        <Version>1.8.0</Version>
    </PackageUpdate>
</Updates>"""

    monkeypatch.setattr(
        update_service,
        "get_update_manager_state",
        lambda: update_service.UpdateManagerState(
            version="1.7.13",
            channel="stable",
            update_repository_url="https://example.test/updates/",
            maintenance_tool_path=Path("C:/Screph/uninstall.exe"),
        ),
    )
    monkeypatch.setattr(update_service, "resolve_components_file_path", lambda: None)
    monkeypatch.setattr(
        update_service,
        "_fetch_updates_xml_payload",
        lambda updates_xml_url, current_version, timeout_sec: updates_xml.encode("utf-8"),
    )

    result = update_service.check_for_updates()

    assert result.checked_successfully is True
    assert result.is_update_available is True
    assert result.package_name == "com.screph.boteye"
    assert result.package_title == "Screph Application"
    assert result.current_version == "1.7.13"
    assert result.latest_version == "1.8"
    assert result.prompt_token == "1.8"


def test_check_for_updates_rejects_plain_http_repository(monkeypatch):
    monkeypatch.setattr(
        update_service,
        "get_update_manager_state",
        lambda: update_service.UpdateManagerState(
            version="1.7.13",
            channel="stable",
            update_repository_url="http://example.test/updates/",
            maintenance_tool_path=Path("C:/Screph/uninstall.exe"),
        ),
    )

    result = update_service.check_for_updates()

    assert result.checked_successfully is False
    assert result.is_update_available is False
    assert "https" in (result.error_message or "")


def test_should_prompt_for_update_uses_prompt_token_from_component_updates():
    class _Settings:
        def __init__(self):
            self._values = {"updates.last_prompted_version": ""}

        def get_setting(self, key, default=None, expected_type=None):
            return self._values.get(key, default)

        def set_setting(self, key, value):
            self._values[key] = value

    settings = _Settings()
    prompt_token = "com.screph.boteye.app.pro_agent=1.7.13.1"

    assert update_service.should_prompt_for_update(settings, prompt_token) is True

    update_service.remember_prompted_update_version(settings, prompt_token)

    assert update_service.should_prompt_for_update(settings, prompt_token) is False


@pytest.mark.parametrize("scenario", ["unrelated", "unchanged_components", "entities", "invalid_version"])
def test_update_check_does_not_invent_an_update_or_raise_on_rejected_xml(monkeypatch, scenario):
    primary = update_service.PRIMARY_PACKAGE_NAME
    component = primary + ".app.core"
    monkeypatch.setattr(update_service, "get_update_manager_state", lambda: update_service.UpdateManagerState(
        "1.7.13", "stable", "https://example.test/updates/", None,
    ))
    installed = {}
    if scenario == "unchanged_components":
        installed[component] = update_service.PackageVersionInfo(component, "1.7.13")
        payload = (
            f"<Updates><PackageUpdate><Name>{component}</Name><Version>1.7.13</Version></PackageUpdate>"
            f"<PackageUpdate><Name>{primary}</Name><Version>90.0</Version></PackageUpdate></Updates>"
        )
    elif scenario == "unrelated":
        payload = "<Updates><ApplicationVersion>90.0</ApplicationVersion><PackageUpdate><Name>other.app</Name><Version>99.0</Version></PackageUpdate></Updates>"
    elif scenario == "entities":
        payload = '<!DOCTYPE Updates [<!ENTITY name "package">]><Updates>&name;</Updates>'
    else:
        payload = f"<Updates><PackageUpdate><Name>{primary}</Name><Version>invalid-90.0-text</Version></PackageUpdate></Updates>"
    monkeypatch.setattr(update_service, "get_installed_package_versions", lambda: installed)
    monkeypatch.setattr(update_service, "_fetch_updates_xml_payload", lambda *_: payload.encode())
    result = update_service.check_for_updates()
    assert not result.is_update_available
    assert result.checked_successfully is (scenario == "unchanged_components")


def test_installed_component_xml_rejects_entities_without_raising(monkeypatch, tmp_path):
    path = tmp_path / "components.xml"
    path.write_text('<!DOCTYPE Packages [<!ENTITY name "package">]><Packages>&name;</Packages>', encoding="utf-8")
    monkeypatch.setattr(update_service, "resolve_components_file_path", lambda: path)
    assert update_service.get_installed_package_versions() == {}
    assert not update_service.is_version_newer("unparseable", "1.0")
