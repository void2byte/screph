from urllib.request import urlopen

import pytest

from ide_interaction.codegen.editor_host import (
    monaco_assets_path,
    monaco_runtime_assets_ready,
    start_static_asset_server,
)


@pytest.mark.skipif(not monaco_runtime_assets_ready(),
                    reason="the editor is not built; see monaco_frontend/README.md")
def test_static_asset_server_serves_monaco_index():
    handle = start_static_asset_server(monaco_assets_path())
    try:
        with urlopen(handle.url_for("index.html"), timeout=5) as response:
            body = response.read().decode("utf-8")
    finally:
        handle.stop()

    assert "Screph Monaco Editor" in body
    assert "./assets/" in body
    assert handle.base_url.startswith("http://127.0.0.1:")


def test_static_asset_server_rejects_missing_root(tmp_path):
    with pytest.raises(FileNotFoundError):
        start_static_asset_server(tmp_path / "missing")
