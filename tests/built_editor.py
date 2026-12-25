"""Mark for tests that open the real Screph Code editor.

A source copy has no editor until it is built in
ide_interaction/codegen/editor_host/monaco_frontend.
"""

import pytest

from ide_interaction.codegen.editor_host import monaco_runtime_assets_ready

EDITOR_BUILT = monaco_runtime_assets_ready()
NOT_BUILT_REASON = "the editor is not built; see monaco_frontend/README.md"
needs_built_editor = pytest.mark.skipif(not EDITOR_BUILT, reason=NOT_BUILT_REASON)
