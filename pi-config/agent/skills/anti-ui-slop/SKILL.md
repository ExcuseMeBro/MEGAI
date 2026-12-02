---
name: anti-ui-slop
description: Required design contract and finish check for all UI design, implementation, fixes, or reviews. Adapt the project's visual language, cover real content and states, and prevent template-driven UI on web, desktop and mobile.
disable-model-invocation: true
---

# Anti UI Slop

1. **Ground the work.** Read the brief, supplied reference, existing screen, tokens, and reusable components. A screenshot or Figma reference is the visual spec when matching is requested. For an extension or small fix, keep the current system; invent a new direction only for new work or an approved redesign.
2. **Make a small design contract.** Identify who uses this UI, their main task, the primary action or information, and the states that matter. For a new surface, settle hierarchy, layout, type, surfaces and component reuse before editing. For a small change, settle only what's affected. For unfamiliar patterns, compare shipped local screens or public examples and adapt the behavior, not the branding. Keep private material local.
3. **Build the real flow.** Use meaningful product content and established tokens. Let the primary task lead; remove decoration, redundant cards, badges or copy that compete with it. Handle long and missing content, and relevant loading, empty, error, success and disabled states. Validate that actions work, including keyboard, focus and touch where applicable.
4. **Check the result.** Inspect the changed UI at representative widths, themes and states using available evidence and the project's permitted checks. On web, apply `web-design-guidelines`; after editing code, run the project's prescribed checker, including `ai-design-check` under the global Pi routing. Fix material issues in scope. If a visual run wasn't authorized or available, report what was actually checked and don't claim visual verification. In a review-only task, report findings without editing.

Adapted for Pi from [Uizze Anti UI Slop](https://github.com/uizze/uizze/tree/5a37a6329fbad3666c3207392a6a7c0110e92efb/skills/anti-ui-slop). The skill runs locally without installers, hooks, a service account or browser access.
