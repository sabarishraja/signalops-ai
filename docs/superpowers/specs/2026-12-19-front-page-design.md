# Front page and visual redesign

## Why

The public link (signalops.sabarishraja.com) is opened mostly by recruiters, hiring managers, and vendor CEOs who might be pitched. Today it drops them straight into a dashboard that looks like a generic teal SaaS template. Nothing says what SignalOps is or who built it, and the first thing on screen is "Kong AI Gateway", so it reads as a Kong tool. They give it about 30 seconds. In that time they should understand the idea ("every line traces to a source"), see it working, and know who built it.

## Goals

- A public front page at `/` that explains SignalOps in one screen and proves the idea with a live-looking example draft.
- The dashboard moves to `/app` and adopts the same visual system. Its layout and behaviour stay the same.
- One visual language across both, built around the fact-checker's marks:
  - **yellow highlight:** from a source
  - **lilac highlight:** seller claim
  - **red wavy underline:** no source
- Proper link previews and icons: favicon, Open Graph image, meta tags.

## Non-goals

- "Run it on your company" (seller profile from a website). This is the agreed next feature, and the front page's main button will later point to it.
- Dashboard restructuring, new dashboard features, dark mode.
- A separate marketing site or a build step.

## Anti-goals

- Generic AI-landing tells:
  - cream with a terracotta accent
  - gradient blobs
  - an all-caps eyebrow over every heading
  - identical shadowed cards
  - a fade-up animation on every section
- Claims the evals don't support. Numbers on the page must match `evals/baseline.json` and the README.
- Third-party requests from visitors' browsers (fonts, analytics).

## Approaches considered

1. **Front page served by the same FastAPI app at `/`, dashboard at `/app` (chosen).** One deploy, one domain, plain HTML and CSS. Link previews and search engines read the content without running JavaScript.
2. **Separate static site** (for example on sabarishraja.com) linking to the app. Rejected: two deploys, and the story is split across domains.
3. **Front page as a view inside the dashboard's JavaScript app.** Rejected: empty HTML until the JavaScript runs, so link previews and SEO break, and the first load is slower.

## Decisions (from the conversation)

- **Direction B "Highlighter".** White and graphite chrome, with a big tight grotesk headline. The three marks are the only colour.
- **Drafts in the dashboard borrow A's "Footnoted" idea.** Each draft line shows its source as a numbered note, so the source sits beside the line.
- **Front page sections, in order:**
  1. Nav: How it works, Accuracy, Case study, GitHub, and "Open the live demo".
  2. Hero: the headline "Every line in your outreach traces to a source.", a one-sentence lede, and buttons "Open the live demo" (`/app`) and "Read the case study". Beside them, an example email with the three marks. Hover or keyboard focus on a mark reveals its source.
  3. How it works: five numbered stages (a real sequence).
  4. Two agents, one budget: Writer and Fact-checker loop, at most 2 rounds and 4 model calls.
  5. Measured, including where it misses: dev and holdout numbers, with one honest paragraph.
  6. Built by Sabarish Raja. Copy drafted by Claude; links are GitHub only, until the owner supplies LinkedIn.
  7. Footer: "SignalOps is an independent project. Not affiliated with Kong or any vendor in its seller profiles."

## Visual system (tokens)

- `--ink #22262B`, `--mute #5C626A`, `--line #E4E4E1`, `--paper #FFFFFF`, `--wash #F5F5F2`
- `--src #FFE873` (from a source), `--sel #DCD6FF` (seller claim), `--no #E0483E` (no source)
- Fonts, self-hosted woff2 (OFL):
  - **Schibsted Grotesk:** UI and headings
  - **Source Serif 4:** draft and email text only, so drafts read as documents
- Buttons:
  - primary: solid ink
  - secondary: ink outline
- Radius: 5–8px.
- No shadows except dialogs.
- Status colours:
  - positive: muted green
  - warning: amber
  - danger: `--no`

## Constraints

- CSP is `default-src 'self'`, so fonts and images are served from `/static`.
- Accessibility:
  - visible keyboard focus
  - source notes reachable by keyboard and not hover-only
  - WCAG AA contrast, including text on the highlights
  - `prefers-reduced-motion` respected
- Responsive down to 360px.
- Existing browser tests must keep passing. Their `goto("/")` calls become `goto("/app")`.
- `/` must work in public and local mode. Locally, `/` still shows the front page, and the dashboard is at `/app`.

## Left to the builder

- Exact type scale and spacing.
- The mobile layout of the hero: the draft goes below the copy.
- OG image composition: the headline with one highlighted line, 1200×630 PNG, generated once and committed.
