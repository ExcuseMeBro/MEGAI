# UI design skill routing

For every UI design, implementation, fix, or review (web, desktop, or mobile),
read `designer-me` before choosing a direction, editing, or reviewing code. It
is the one required design read: the gaps our models have without guidance,
the project's taste kit in `design/reference/`, and a table of specialist skills.
Apply this routing to delegated UI work too; do not load design skills for
non-UI tasks.

- Start with the user's brief/reference and the project's DESIGN.md, theme tokens,
  and reusable components. Reuse existing patterns and scales, not one-off
  styling. For screenshot/Figma matching, the reference is the spec. Do not
  redesign an unrelated area.
- Load at most one or two specialists, and only when the task matches a row of
  `designer-me`'s "On demand only" table; read them by path. Specialists are
  hidden from automatic selection on purpose: never load a whole pack up front.
  For an Expo or React Native project read
  `~/.pi/agent/skills/expo-overview/SKILL.md` first, then the ones it names.
- `ui-taste` supplies measured references when the user gave none or asks for a
  look ("like Linear"): run its `scripts/find_refs.py` (1-3 references, name the
  one used) and read only the parts of its SKILL.md you need. References are
  evidence, not a template: never copy a brand's logo, copy, illustrations or
  exact layout; the project's own system and any supplied reference win.
  `shot.py` may render the project's local dev server with headless Playwright
  (not a `/rwbrowser` review); `capture.py` and `find_art.py` reach third-party
  sites, so use them only when the user asks.
- Run these automatically, without being asked, scoped to what the task changed:
  `break-ui` when a UI change renders variable data (names, emails, counts,
  lists, tables, badges, labels from data); `fix-layout-shift` when a web change
  adds or touches async-loaded content, images, fonts, skeletons, banners,
  changing labels or counters, or the user mentions jumping, flicker or CLS.
  `fix-layout-shift` may run its preinstalled headless Playwright script against
  the project's local dev server; that is not a `/rwbrowser` review and uses no
  user browser profile. Skip both for non-web or data-free UI.
- Finish with `designer-me`'s finish step: rendered at 390px and 1440px, empty
  and full, keyboard focus, supported themes. A read-only review reports
  findings without changing source.
- Respect `/rwbrowser` and existing acceptance gates. Don't claim a visual pass
  without rendered evidence. Use only free design aids that need no account,
  API key or paid service. Prefer supplied/local references; use public examples
  when allowed. Skills do not authorize browser runs or third-party connections
  beyond what this file allows.
