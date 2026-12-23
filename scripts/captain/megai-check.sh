#!/bin/bash
# Trusted Mac suite: uses launchd, Mac-local board/worker fixtures, local Git
# pre-push hooks and Kiri. Factory holds the host slot around this entire suite.
set -euo pipefail
node --test tests/*.test.mjs
/usr/bin/python3 -B tests/agent_sync.py
/usr/bin/python3 -B tests/megai_ci.py
/usr/bin/python3 -B tests/task_resources.py
python3 -B -m unittest tests.megai_deliver tests.megai_task_metrics
pi-config/extras/bin/fleet.test.sh </dev/null
