# Front page and visual redesign Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a public front page at `/`, move the dashboard to `/app`, and restyle both in the "Highlighter" visual system.

**Architecture:**
- `web/home.html` is static and served at `/`. `web/index.html` (the dashboard) is served at `/app`.
- Shared tokens and fonts live in `web/tokens.css`, imported by `web/app.css` and `web/home.css`.
- Fonts and the OG image live in `web/` and are served from `/static`.

**Tech Stack:** FastAPI, plain HTML/CSS/JS, pytest, Playwright.

**Spec:** `docs/superpowers/specs/2026-12-19-front-page-design.md`

## Global Constraints

- CSP `default-src 'self'`: no external URLs in HTML or CSS.
- Accuracy numbers on the front page:
  - dev: precision 100%, recall 77%, lines 94%
  - holdout: precision 73%, recall 65%
  - Source: `evals/baseline.json`, in which holdout recall is 0.64. The README rounds it to 65%; use 65% to match the README and the case study.
- Visible focus, AA contrast, reduced motion respected, works at 360px wide.
- Copy is sentence case, with no all-caps labels.

## Review Focus

1. Keyboard users must reach each source note in the hero draft. The marks are focusable and show their note on focus.
2. Old links to `/#campaigns` and the like must still reach the dashboard. `/` redirects any URL with a hash to `/app` with the same hash, via a tiny inline-free script in `home.js`.
3. Public mode at `/` keeps working, including the host check. `/app` has the same security headers.
4. At 360px wide the hero and draft stack, with no horizontal scroll.
5. Highlighted text keeps AA contrast: ink #22262B on #FFE873 and on #DCD6FF.

---

### Task 1: Routes and the front page

**Files:**
- Create: `web/home.html`, `web/home.css`, `web/home.js`, `web/tokens.css`, and `web/fonts/*.woff2` (Schibsted Grotesk and Source Serif 4, latin, variable)
- Modify: `signalops/main.py` (route `/` → `home.html`, `/app` → `index.html`)
- Modify: `web/app.js`, `web/workspace.js` (any absolute `/` link to the dashboard becomes `/app`)
- Test: `tests/test_api.py`, `tests/test_browser.py`

- [ ] Test `test_front_page_and_app_routes`:
  - `/` returns 200 HTML containing "Every line in your outreach traces to a source" and a link with `href="/app"`.
  - `/app` returns the dashboard shell (`id="main"`).
  - Neither references `http` URLs other than `https://github.com/sabarishraja/signalops-ai`.
- [ ] Browser test `test_front_page_hero_marks_reveal_sources`: focusing the first `mark` shows a note containing "careers page". Clicking "Open the live demo" lands on `/app` with the dashboard visible. At 360px wide, `document.documentElement.scrollWidth <= 360`.
- [ ] Browser test `test_old_hash_links_reach_the_dashboard`: `/#campaigns` ends at `/app#campaigns`.
- [ ] Implement, then update the existing browser tests' `goto("/...")` to `/app`.
- [ ] Run the full suite, then commit.

### Task 2: Dashboard restyle

**Files:** `web/app.css`, `web/index.html`, `web/account.js` (draft-line markup), and a browser screenshot check.

- [ ] Re-point the tokens: teal becomes the ink chrome, fonts as in the spec, flatter panels, no shadows, buttons as in the spec.
- [ ] Draft lines:
  - evidence → yellow highlight
  - seller → lilac
  - unsupported → red wavy underline
  - ask/framing → plain

  Numbered source notes in a right column are linked to the evidence. Keep `data-testid`s and button labels so the tests keep passing.
- [ ] Browser test `test_draft_lines_use_source_marks`: the first evidence line has class `line-evidence` and a visible note number.
- [ ] Regenerate `docs/screenshots` and review them visually. Run the suite and commit.

### Task 3: Icons, link preview, docs

- [ ] Use web-asset-generator to make the favicon set and a 1200×630 OG image (headline plus one highlighted line). Store them in `web/`.
- [ ] Add meta tags (description, og:*, twitter:card) to `home.html` with absolute URLs on `https://signalops.sabarishraja.com`.
- [ ] Test `test_front_page_has_link_preview_tags`: the og:image file is served with status 200.
- [ ] README: add a live demo link and say the dashboard lives at `/app`. Add the same link to the case study.
- [ ] Run the full checks, commit, push, deploy, then do a live smoke test of `/` and `/app`.
