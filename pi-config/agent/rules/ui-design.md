# UI design skill routing

For every UI design, implementation, fix, or review (web, desktop, or mobile),
read and apply `anti-ui-slop` before choosing a direction, editing, or reviewing
code. Read actual `SKILL.md` files, not just their catalog entries. Apply this
routing to delegated UI work too; do not load these skills for non-UI tasks.

- Start with the user's brief/reference and the project's DESIGN.md, theme tokens,
  and reusable components. Reuse existing patterns and scales, not one-off
  styling. For screenshot/Figma matching, the reference is the spec: match
  layout, spacing, type, and colors using `interface-design` fidelity guidance.
  Do not redesign an unrelated area.
- For the primary workflow, use `interface-design` for product UI, `hallmark`
  for new websites, or `unslop` for AI-looking UI cleanup. The Expo/EAS skills
  are not in the skill list: for an Expo or React Native project read
  `~/.pi/agent/skills/expo-overview/SKILL.md` first, then the ones it names there
  (`expo-design-system`, `mobile-native`, ...).
  Follow the project's own platform guidance where available.
- Use `anti-ui-slop` reference guidance for unfamiliar patterns. Read
  `design-taste-frontend` for web art direction on new sites or approved visual
  redesigns, and `emil-design-eng` for interaction, motion, or component polish.
  Skip specialists that won't affect the task.
- Read `ui-taste` when building, restyling or reviewing a screen (landing,
  pricing, dashboard, docs, settings, login, mobile screen) or setting up a
  design system. Start with its `scripts/start.py`, then use `find_refs.py` to
  settle concrete decisions from the measured library screens (1-3 references,
  name the one used). References are evidence, not a template: never copy a
  brand's logo, copy, illustrations or exact layout, and the project's own
  system and any supplied reference still win. Run its review checklist on the
  rendered result. `shot.py` may render the project's local dev server with
  headless Playwright (not a `/rwbrowser` review); `capture.py` and
  `find_art.py` reach third-party sites, so use them only when the user asks.
- Run these automatically, without being asked, scoped to what the task changed:
  `break-ui` when a UI change renders variable data (names, emails, counts,
  lists, tables, badges, labels from data); `fix-layout-shift` when a web change
  adds or touches async-loaded content, images, fonts, skeletons, banners,
  changing labels or counters, or the user mentions jumping, flicker or CLS.
  `fix-layout-shift` may run its preinstalled headless Playwright script against
  the project's local dev server; that is not a `/rwbrowser` review and uses no
  user browser profile. Skip both for non-web or data-free UI.
- Before finishing web UI code or review, read `web-design-guidelines` and apply
  its relevant checks. For UI code changes, read `ai-design-check` before editing and
  run its checker on changed UI files afterward; fix actionable findings. Review
  applicable states, responsive widths, keyboard/focus, and supported themes.
  A read-only review reports findings without changing source.
- Respect `/rwbrowser` and existing acceptance gates. Don't claim a visual pass
  without rendered evidence. Use only free design aids that need no account,
  API key or paid service. Prefer supplied/local references; use public examples
  when allowed. Skills do not authorize browser runs or third-party connections.
