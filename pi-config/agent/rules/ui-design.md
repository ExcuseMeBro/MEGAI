# UI design skill routing

For every UI design, implementation, fix or review (web, desktop or mobile; delegated work
too), read `designer-me` before choosing a direction, editing or reviewing code. It is the
one required design read: the gaps our models have without guidance, the project's taste kit
in `design/reference/`, and a table of specialist skills. Skip it for non-UI tasks.

- Start with the user's brief/reference and the project's DESIGN.md, theme tokens and
  reusable components. Reuse existing patterns and scales, not one-off styling. For
  screenshot/Figma matching the reference is the spec; do not redesign an unrelated area.
- Load at most one or two specialists, and only when the task matches a row of
  `designer-me`'s "On demand only" table; read them by path. For an Expo/React Native
  project read `~/.pi/agent/skills/expo-overview/SKILL.md` first, then the ones it names.
- `ui-taste` supplies measured references when the user gave none or asks for a look
  ("like Linear"): run its `scripts/find_refs.py` (1-3 references, name the one used) and
  read only what you need. References are evidence, not a template: never copy a brand's
  logo, copy, illustrations or exact layout; the project's system wins. `shot.py` may render
  the project's local dev server headless (not a `/rwbrowser` review); `capture.py` and
  `find_art.py` reach third-party sites, so use them only when the user asks.
- Run these automatically, scoped to what the task changed: `break-ui` when a UI change
  renders variable data (names, emails, counts, lists, tables, badges, labels from data);
  `fix-layout-shift` when a web change adds or touches async content, images, fonts,
  skeletons, banners, changing labels or counters, or the user mentions jumping, flicker or
  CLS (`fix-layout-shift` may run its preinstalled headless Playwright script against the
  local dev server; that is not a `/rwbrowser` review). Skip both for non-web or data-free UI.
- Use only free design aids that need no account, API key or paid service.

## Verify UI changes by state

For implementation and fixes, test changed views and affected consumers first. Reuse the
project's test runner and fixtures. Render the real component directly in each reachable
state, not a copy or a click-through from login. Use synthetic data, fixed time, fonts and
animation frames. Keep overrides in tests, never in production routes.

- Cover applicable loading, empty, populated, error/retry, restricted and domain states.
  Assert which text and actions appear or stay hidden, and check overflow. Exercise the
  changed transition too: rendering the result alone cannot prove the action works.
- Flutter: use widget tests with provider/repository overrides and existing shot or golden
  helpers, without an emulator. Web (React/Next, Vue/Nuxt): use component fixtures with
  mocked queries or API responses. Static HTML proves content, not layout or pixels.
- Finish `designer-me` checks: empty and full, main action, keyboard focus, supported
  themes, 390px and 1440px on responsive web. On mobile use supported widths including
  the narrowest. Exercise long translations and enlarged text together on a narrow view.
  Use representative combinations per change; run the full required matrix and suites.
- Inspect fresh renders grouped by screen/state/theme/size/locale/text scale. Compare to
  approved goldens under matching conditions; inspect diffs, fix and rerun. Never auto-accept
  new baselines. Without a baseline, inspect against the reference and report the gap.
  Report covered states, evidence paths and omissions. No visual pass without rendered evidence.

Keep real integration and E2E checks for critical journeys. Fixtures never replace required
acceptance gates. Browser/E2E: Flashwright only. Browser review only on `/rwbrowser` or
required acceptance. Read-only reviews inspect available evidence and report gaps without edits.
