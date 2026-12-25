#!/usr/bin/env bash
# Static policy contract; actual Git ownership/delivery needs runtime evidence.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
python3 -B - "$ROOT" <<'PY'
from pathlib import Path
import sys
root = Path(sys.argv[1])
profile = (root / 'pi-defaults/AGENTS.md').read_text()
workflow = (root / 'pi-defaults/skills/pi-workflow/SKILL.md').read_text()
lifecycle = (root / 'skills/agent-worktree-lifecycle/SKILL.md').read_text()
for text, required in (
    # Dev delivery is pre-approved and the profile/workflow no longer route through
    # `megai queue` (retired there in adda3c0); main, publishing and force-push stay reserved.
    (profile, ('separate, verified task-owned worktree', 'never edit, stage or commit task source in the dev/main checkout',
               'Main promotion and publishing require separate explicit approval',
               'Still reserved for explicit approval: main, releases, tags, publishing, force-push')),
    (workflow, ('git worktree add -b task/<slug>', 'Never edit, stage or commit source directly on dev/main',
                'Main promotion and publishing require separate explicit approval', 'Never force-push')),
    (lifecycle, ('Every Git source writer uses a separate task-owned worktree',
                'If identity or exclusive ownership is uncertain, block Git writes',
                'Reserve all integration targets atomically with `megai queue`',
                'remove only a released, clean, task-owned worktree', 'Do not use force')),
):
    for clause in required:
        assert clause in text, f'Missing policy contract: {clause}'
    assert 'pa' + 'seo' not in text.lower()
print('Isolated native-Git delivery: static policy checks passed')
PY
