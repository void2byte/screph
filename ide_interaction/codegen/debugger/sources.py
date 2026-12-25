"""Version-bound debug navigation, using the existing semantic CodeLink index."""
from __future__ import annotations

from pathlib import Path

from ..navigation.contracts import CodeAnchor, text_digest
from ..navigation.index import contained_path, read_bounded


class DebugSources:
    def __init__(self, root, index):
        self.root = Path(root).resolve() if root else None
        self.links = tuple(index.links) if index else ()
        self.digests = {}
        if index is not None and self.root:
            for relative, digest in index.source_digests.items():
                self.digests[str(contained_path(self.root, relative))] = digest
        for link in self.links:
            if isinstance(link.anchor, CodeAnchor) and self.root:
                self.digests[str(contained_path(self.root, link.anchor.path))] = link.anchor.text_sha256

    def bind_program(self, path, digest):
        self.digests[str(Path(path).resolve())] = digest

    def verified_text(self, path, editor_text=None):
        path = Path(path).resolve()
        expected = self.digests.get(str(path))
        if not expected:
            return None
        try:
            import io
            import tokenize
            data = read_bounded(path)
            encoding, _ = tokenize.detect_encoding(io.BytesIO(data).readline)
            text = data.decode(encoding)
        except (OSError, ValueError, UnicodeError, SyntaxError):
            return None
        if text_digest(text) != expected or (editor_text is not None and text_digest(editor_text) != expected):
            return None
        return text

    def at_line(self, path, line, editor_text=None):
        if self.root is None or self.verified_text(path, editor_text) is None:
            return ()
        try:
            relative = Path(path).resolve().relative_to(self.root).as_posix()
        except ValueError:
            return ()
        # Only explicit indexed ranges, never nearby identifiers or guessed values.
        return tuple(link for link in self.links if isinstance(link.anchor, CodeAnchor)
            and link.anchor.path == relative and link.anchor.text_sha256 == self.digests.get(str(Path(path).resolve()))
            and link.anchor.range.start_line <= line
            and (line < link.anchor.range.end_line or
                 (line == link.anchor.range.end_line and link.anchor.range.end_column > 1)))


def action_comment(text, line):
    """Show adjacent authored comments as context, not as an execution receipt."""
    rows = text.splitlines()
    result = []
    for row in reversed(rows[max(0, line - 5):max(0, line - 1)]):
        if not row.strip().startswith('#'):
            break
        result.append(row.strip())
    return '\n'.join(reversed(result))
