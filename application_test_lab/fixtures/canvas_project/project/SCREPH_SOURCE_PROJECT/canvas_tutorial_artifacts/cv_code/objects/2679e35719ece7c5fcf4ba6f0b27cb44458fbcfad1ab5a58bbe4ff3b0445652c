"""Explicit candidate launch entrypoint; imports never start CV execution."""
from pathlib import Path
import importlib.util
import sys

def main():
    package_root = Path(__file__).resolve().parent
    spec = importlib.util.spec_from_file_location("delivered_cv", package_root / "__init__.py", submodule_search_locations=[str(package_root)])
    package = importlib.util.module_from_spec(spec)
    sys.modules["delivered_cv"] = package
    spec.loader.exec_module(package)
    import numpy as np
    from delivered_cv.pipeline import run
    from delivered_cv._runtime import write_result, runtime_identity
    image = np.load(sys.argv[1], allow_pickle=False)
    write_result({'output': run(image), 'environment': runtime_identity()}, sys.argv[2])

if __name__ == "__main__":
    main()
