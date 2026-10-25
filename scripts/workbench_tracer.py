#!/usr/bin/env python3
"""Fixed source-checkout launcher; invoke using configured Python -I -B.

Only the graph application path is bootstrapped. Installed SDKs and their
installation metadata are neither replaced nor modified.
"""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from salmongraph.workbench import main

if __name__ == "__main__":
    raise SystemExit(main())
