---
name: designer-me
description: The one design skill for building or changing any interface (web, desktop, mobile, a single HTML file, a dashboard, a landing page). It lists only what our models get wrong when nobody tells them, plus the project's taste kit (two fonts, one icon set, a palette, reference images) saved in design/reference/. Use every time you build or restyle UI, before writing markup or styles.
---

# designer-me

Our models already build working, tidy UI. Left alone they build the *same* UI every time. This skill is only the gap between that default and good work. Read it once per UI task, then build. Specialist skills are on demand (end of this file), not up front.

## 1. Load or create the taste kit

Look for, in order: the project's `DESIGN.md` or theme tokens, then `design/reference/*.md`. If the project already has a visual language, that is the kit; follow it and stop here.

If there is no kit, write `design/reference/<style-name>.md` before any markup:

- **Fonts:** two from Google Fonts (or the project's licensed fonts): one display with character, one text face that reads well small. Not `system-ui` alone, not Inter or Roboto as the display face. Load them properly (`<link>` with `display=swap`, or `next/font`) and set fallback metrics so nothing jumps.
- **Icons:** one set for the whole product. Reuse the project's set; for a new project use Hugeicons (stroke rounded), Lucide or Phosphor. No hand-drawn one-off SVGs next to library icons, no emoji as icons.
- **Palette:** 5–7 named tokens (background, surface, text, muted, line, accent, danger) for light, and dark if the product has it. Derive them from the product's metaphor, not from Tailwind's zinc + indigo.
- **References:** if the user gave images (Pinterest, screenshots, sites), save their paths and one line each on the *feeling and mechanism* to keep: what makes it feel that way, not what to copy. If they gave none, run `ui-taste`'s `scripts/find_refs.py "<screen + product>" --sheet refs.png` once and pick 1–3 measured screens (real fonts, type scale, colours, radii); read only the parts of `ui-taste` you need for that.
- **Motion profile:** one easing (for example `cubic-bezier(.2,.8,.2,1)`), two durations (≈150ms for feedback, ≈250ms for enter/exit).

Keep the file under 40 lines. The next UI task in this project reads it instead of choosing again.

## 2. Write a 5-line brief

(a) the one thing this product does that others can't copy, (b) the metaphor the UI is built around (a money tool feels like a ledger, a sketch tool feels like paper), (c) the 1–3 things the user does on the main screen, (d) the feeling, (e) the product's name and voice. Every screen expresses (a) through (b). Metaphor beats style.

## 3. Defaults our models produce, and what to do instead

Seen in our baseline test (no skills, "todo list + canvas tool in one HTML file"): it worked, and looked like every other app.

| Default it reaches for | Do instead |
| --- | --- |
| `system-ui` everywhere | The kit's two fonts, with a real type scale (display, title, body, small) |
| Tailwind zinc greys + indigo/violet accent, purple→pink gradient logo square | The kit's palette; one accent used sparingly; no gradient logo, no gradient text |
| Generic name and copy ("Studio", "Today's tasks", "Add a task and press Enter") | A name and short, human copy from the brief's voice |
| Category layout: sidebar card + main card, hero + 3 feature boxes | Layout from the metaphor and the 1–3 main actions; question every panel |
| A rainbow row of 8 colour dots, counters and badges as filler | A curated set that fits the palette; show a number only when the user needs it |
| Only 120ms colour transitions on hover | Items enter and leave (opacity + small translate/scale, 200–250ms), press feedback (`scale(.97)`), state changes animate; respect `prefers-reduced-motion` |
| Light mode only | Dark mode from the kit when the product is used for long sessions or at night |
| Mobile as a squeezed desktop: toolbars wrap into rows over the content, panels stacked 50/50 | Design 390px first: one primary surface, secondary UI in a sheet, tab bar or overflow menu, touch targets ≥44px |
| Empty state that is a blank area or seeded fake data | A designed first 10 seconds: real copy, one clear call to action |
| With a strong concept: basics break. New items spawn on one spot and cover each other, cards run past the screen edge at 390px | Every new item lands where it is fully readable; nothing crosses the viewport edge; the concept never costs a working list |

## 4. Rules that matter

- **Defaults are the enemy.** If the screen could be any product in its category, redesign it before polishing it.
- **First principles.** Every element serves the main actions or goes. Don't add features nobody asked for.
- **Native naming.** Prefer the product's own words over category words (dashboard, project, new X). Quiet creation ("keep this") beats a permanent "+ New".
- **Steal like an artist.** From a reference keep the feeling and the mechanism; change shapes, positions and metaphor.
- **Constraints first.** Work inside the user's stack and dislikes, and never sneak back something they rejected.
- **Small things count.** Labels, icons, focus rings, hover, loading, error and empty states are all designed, none default.

## 5. Finish

Render it and look, with a headless browser if you have one: 390px and 1440px, empty, then after adding three items of different lengths and using the main action once. Check keyboard focus and dark mode if present. Fix anything that overlaps, overflows or looks default, then look again. Then end your reply with one line naming the big idea that ties the design together, and one honest question that challenges an assumption in the product. No praise padding.

## On demand only

Pick at most one or two of these, only when the task matches the row, and read them by path (all under `~/.pi/agent/skills/`). Never load a whole pack.

| When the task is… | Read |
| --- | --- |
| Matching a screenshot or Figma exactly; dense product UI (dashboards, admin, settings) | `interface-design` |
| A brand-new marketing site or landing page | `hallmark`, art direction: `design-taste-frontend` |
| Cleaning up an existing screen that looks AI-made | `unslop` |
| Choosing a style, palette or font pairing for an unfamiliar industry | `ui-ux-pro-max` (run `scripts/search.py "<query>" --domain style\|color\|typography`, don't read its data files) |
| Adding or fixing motion | `animate`; review: `review-animations`; whole-app pass: `improve-animations`; jank: `animation-performance`; drag/swipe: `gestures`; sequences: `choreograph`; too much motion: `remove-animations` |
| Component polish (hover, press, popovers, tooltips) | `emil-design-eng` |
| Picking a UI library | `pick-ui-library` |
| A quick throwaway prototype to compare directions | `prototype` |
| Learning the user's taste from examples they like | `learn-taste` |
| Apple-platform look or SwiftUI | `apple-design`, `write-swift` |
| A web app that must feel native on phones | `mobile-native` |
| React/Next.js code quality and performance | `react-best-practices`, `composition-patterns`, page transitions: `react-view-transitions` |
| React Native | `react-native-skills`, Expo: `expo-overview` |
| Accessibility or web guideline review | `web-design-guidelines`, code checker: `ai-design-check` |

Worst-case data (`break-ui`) and layout shift (`fix-layout-shift`) run automatically per `~/.pi/agent/rules/ui-design.md`.
