#!/usr/bin/python3 -I
"""Linux worker entry point. Do not fall back to a local board."""
from pathlib import Path
import runpy
import sys


if __name__ == "__main__":
    core = runpy.run_path(str(Path.home() / ".local/lib/megai-team/megai_team.py"))
    sys.exit(core["main"](worker_host=True))
