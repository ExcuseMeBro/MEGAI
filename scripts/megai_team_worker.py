#!/usr/bin/python3 -I
"""Linux worker entry point. Do not fall back to a local board."""
from pathlib import Path
import runpy
import sys


if __name__ == "__main__":
    lib = Path.home() / ".local/lib/megai-team"
    if Path(sys.argv[0]).name == "megai-task-metrics":
        # Spawned collectors must be able to import the module by name.
        sys.path.insert(0, str(lib))
        import megai_task_metrics
        sys.exit(megai_task_metrics.main(["--no-brokan", *sys.argv[1:]]))
    core = runpy.run_path(str(lib / "megai_team.py"))
    sys.exit(core["main"](worker_host=True))
