"""Run from the source-checkout root: python scripts/dev/run_screph_tour.py --preflight."""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from application_test_lab.guided_tour.launcher import main

if __name__ == '__main__':
    raise SystemExit(main())
