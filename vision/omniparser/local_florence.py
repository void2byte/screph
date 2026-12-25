"""Load the local Florence implementation without a remote auto_map/cache lookup."""

from importlib.machinery import ModuleSpec
from pathlib import Path
import sys
from types import ModuleType
import uuid

from vision.model_paths import contained_model_path


class LocalFlorenceCode:
    """Own one isolated package of the three declared local implementation files."""

    def __init__(self, root: Path):
        self._modules: dict[str, ModuleType] = {}
        namespace = f"_screph_florence_{uuid.uuid4().hex}"
        package = ModuleType(namespace)
        package.__package__ = namespace
        package.__path__ = []
        package.__spec__ = ModuleSpec(namespace, loader=None, is_package=True)
        self._modules[namespace] = package
        sys.modules[namespace] = package
        try:
            for name in ("configuration_florence2", "modeling_florence2", "processing_florence2"):
                path = contained_model_path(root, f"{name}.py")
                qualified = f"{namespace}.{name}"
                module = ModuleType(qualified)
                module.__file__ = str(path)
                module.__package__ = namespace
                module.__spec__ = ModuleSpec(qualified, loader=None, origin=str(path))
                self._modules[qualified] = module
                sys.modules[qualified] = module
                # Compile the current bytes: a same-second replacement must not
                # reuse a timestamp-based .pyc from a previous model version.
                exec(compile(path.read_bytes(), str(path), "exec"), module.__dict__)
                setattr(package, name, module)
            self.config_class = package.configuration_florence2.Florence2Config
            self.model_class = package.modeling_florence2.Florence2ForConditionalGeneration
            self.processor_class = package.processing_florence2.Florence2Processor
        except BaseException:
            self.close()
            raise

    def close(self) -> None:
        for name, module in reversed(self._modules.items()):
            if sys.modules.get(name) is module:
                del sys.modules[name]
        self._modules.clear()
