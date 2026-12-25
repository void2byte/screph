"""Apply verified modules in memory, before the program imports them.

The bytes that are executed are the bytes that were verified: they come from the signed file
itself, never from a separate file and never from ``__pycache__``. ``__file__`` keeps the path
of the original module, so resources beside it are found; tracebacks name the change instead.
"""

from __future__ import annotations

from importlib.machinery import ModuleSpec
from importlib.util import decode_source, spec_from_file_location
from pathlib import Path
import sys
from types import CodeType, ModuleType

from .documents import MAX_FILE_BYTES, ChangeRefused, ModuleFile, ProgramChange, need, source_digest


def check_base(root: Path, change: ProgramChange) -> None:
    """Refuse a change that was made for other source files than the ones in this copy."""
    root, same, other = Path(root), 0, ""
    added = {item.module for item in change.modules if item.is_package}
    for item in change.modules:
        path = root / item.path
        try:
            current = source_digest(path.read_bytes()) if path.stat().st_size <= 2 * MAX_FILE_BYTES else ""
        except FileNotFoundError:
            current = None
        except OSError:
            raise ChangeRefused("base_unreadable", item.path) from None
        if current == item.sha256:
            same += 1
        elif current != item.base_sha256:
            other = other or item.path
        elif item.base_sha256 is None:
            twin = path.with_suffix("") if not item.is_package else path.parent.with_suffix(".py")
            need(not twin.exists(), "base_changed", item.path)
            parent = path.parent.parent if item.is_package else path.parent
            need((root / item.path.partition("/")[0]).is_dir()
                 and (parent.is_dir() or item.module.rpartition(".")[0] in added), "base_changed", item.path)
    if same and same == len(change.modules):
        # The other parts of the change are not in the common version.
        need(change.view or change.extension, "change_already_included")
        return
    need(not other and not same, "base_changed", other)


class _ChangedModule:
    """Loader of one module whose code is already verified and compiled."""

    def __init__(self, item: ModuleFile, code: CodeType, path: str) -> None:
        self.name, self.path, self._item, self._code = item.module, path, item, code

    def create_module(self, spec: ModuleSpec) -> None:
        return None

    def exec_module(self, module: ModuleType) -> None:
        module.__dict__.pop("__cached__", None)  # there is no cache file
        exec(self._code, module.__dict__)

    # Read by linecache, inspect, pkgutil and runpy.
    def is_package(self, fullname: str | None = None) -> bool:
        return self._item.is_package

    def get_code(self, fullname: str | None = None) -> CodeType:
        return self._code

    def get_source(self, fullname: str | None = None) -> str:
        return decode_source(self._item.content)

    def get_filename(self, fullname: str | None = None) -> str:
        return self.path

    def get_data(self, path: str) -> bytes:
        return Path(path).read_bytes()

    def get_resource_reader(self, fullname: str):
        if not self._item.is_package:
            return None
        from importlib.readers import FileReader

        return FileReader(self)


class ChangedModules:
    """Finder that answers only for the modules named by the applied changes."""

    def __init__(self, root: Path) -> None:
        self._root = Path(root)
        self._loaders: dict[str, _ChangedModule] = {}

    @property
    def modules(self) -> tuple[str, ...]:
        return tuple(self._loaders)

    def add(self, change: ProgramChange) -> None:
        """Take the whole change or nothing: a mix of old and new files was tested by nobody."""
        check_base(self._root, change)
        late = [item.module for item in change.modules if item.module in sys.modules]
        need(not late, "modules_already_loaded", ", ".join(sorted(late)))
        taken = [item.module for item in change.modules if item.module in self._loaders]
        need(not taken, "change_overlaps", ", ".join(sorted(taken)))
        loaders = {}
        for item in change.modules:
            try:
                code = compile(item.content, f"<change {change.request_number}>/{item.path}", "exec",
                               dont_inherit=True)
            except (SyntaxError, ValueError) as error:
                raise ChangeRefused("change_does_not_compile", f"{item.path}: {error}") from None
            loaders[item.module] = _ChangedModule(item, code, str(self._root / item.path))
        self._loaders.update(loaders)

    def find_spec(self, fullname: str, path=None, target=None) -> ModuleSpec | None:
        loader = self._loaders.get(fullname)
        if loader is None:
            return None
        return spec_from_file_location(
            fullname, loader.path, loader=loader,
            submodule_search_locations=[str(Path(loader.path).parent)] if loader.is_package() else None)

    def install(self) -> None:
        if self._loaders and self not in sys.meta_path:
            sys.meta_path.insert(0, self)
