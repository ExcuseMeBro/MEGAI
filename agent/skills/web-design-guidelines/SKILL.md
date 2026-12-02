---
name: web-design-guidelines
description: Review web UI changes against Vercel Web Interface Guidelines for accessibility, keyboard and focus, forms, motion, responsive content, performance, navigation, touch, themes and locale. Runs as an offline source review, not a browser check.
license: MIT
disable-model-invocation: true
---

# Web Design Guidelines

Read the bundled [Vercel checklist](references/command.md) offline. Apply its Rules to the requested files or changed web UI, including relevant shared components. Check the applicable rules with project and user constraints in mind: semantic controls already have keyboard behavior; preserve meaningful autocomplete and zoom; don't force URL sync, libraries or Title Case when they don't fit. Treat performance heuristics as investigation prompts, not mandates to add dependencies.

When editing UI, fix actionable findings in scope and run the required project checks. For a read-only audit, report findings by severity with `path:line`, user impact and a concrete fix; don't modify source. Keep runtime-only or rendered checks separate from static findings. This checklist does not run tools, replace `ai-design-check`, or authorize a browser.

Snapshot: [vercel-labs/web-interface-guidelines@434b7f91364665f2f733b310ec54809bf8f37937](https://github.com/vercel-labs/web-interface-guidelines/tree/434b7f91364665f2f733b310ec54809bf8f37937), `command.md` SHA-256 `d246b026f4f29b5823a9cc857f9edf3d2507002e055e32040cadeaf3b38e0234`. [Upstream MIT license](references/LICENSE).
