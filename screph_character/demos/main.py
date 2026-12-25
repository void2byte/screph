"""Character demonstration composition entry used by the standard Test Lab launcher."""
import os
import runpy
from screph_character.demos.bootstrap import PROJECT, install

if __name__ == "__main__":
    install()
    os.chdir(PROJECT)
    runpy.run_path(str(PROJECT / "main.py"), run_name="__main__")
