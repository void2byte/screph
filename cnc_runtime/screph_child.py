"""Isolated-interpreter entry point. No machine imports, no GUI imports."""
import importlib.util
from pathlib import Path
import sys
import numpy as np
# Explicit application module search path; -I does not include script directory.
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
from cnc_runtime.screph_bridge import to_mask
def main():
    root=Path(sys.argv[1])
    spec=importlib.util.spec_from_file_location("selected_cv",root/"__init__.py",
                                               submodule_search_locations=[str(root)])
    package=importlib.util.module_from_spec(spec);sys.modules["selected_cv"]=package
    spec.loader.exec_module(package)
    from selected_cv.pipeline import run
    frame=np.load(sys.argv[2],allow_pickle=False)
    mask=to_mask(run(frame),sys.argv[4],list(frame.shape[1::-1]))
    np.save(sys.argv[3],mask,allow_pickle=False)
if __name__=="__main__":main()
