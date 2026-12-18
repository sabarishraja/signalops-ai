# Phase 1 — Foundation: public, tested, seller-agnostic

Status: draft for approval · 2026-12-12

## Why

SignalOps is becoming an independent portfolio project that presents its author for **GTM Engineer** roles. A recruiter or hiring manager should be able to click one link from a resume and watch the tool research a real company live. The repository should show professional engineering habits: automated tests on every push, a containerised deployment and clean configuration. The tool must also work for any B2B seller, not only Kong, so the "business solution" story holds.

Phase 1 is the first of five phases. The others are: 2 accuracy testing, 3 workspaces and user accounts (Postgres), 4 integrations (HubSpot, Slack, scheduled monitoring), and 5 case study, demo video and an n8n/Clay example. Each phase gets its own design.

## Goals

1. **Checkpoint:** commit the current uncommitted work (live discovery and confidence levels) as-is, after tests pass.
2. **CI:** a GitHub Actions workflow runs ruff, mypy, a JavaScript syntax check and pytest, including the Chromium browser tests, on every push and pull request. Add a README badge.
3. **Container:** add a Dockerfile and `.dockerignore`. The image runs the app with uvicorn on `$PORT`, as a non-root user, with a health check on `/api/health`. CI builds the image.
4. **Public mode** (`SIGNALOPS_PUBLIC=1`):
   - **Live-run limits:** at most 3 live runs per visitor per UTC day and 30 for the whole site per day. Both numbers are configurable with `SIGNALOPS_VISITOR_DAILY_RUNS` and `SIGNALOPS_SITE_DAILY_RUNS`. A "live run" is any run or retry of a `live` campaign. Offline demo runs are unlimited.
   - **Over the limit:** the API returns HTTP 429 with a plain message. The UI shows it, suggests the offline demo and shows how many live runs are left today.
   - **Visitor identity:** the client IP is taken from `X-Forwarded-For` only when `SIGNALOPS_TRUST_PROXY=1`, and otherwise from the socket peer. It is stored only as a salted SHA-256 hash (`SIGNALOPS_HASH_SALT`, with a random salt generated at startup when unset). The usage table stores (day, visitor_hash, count) plus a site-wide row.
   - **Daily cleanup:** non-sample campaigns, and their accounts, runs and drafts, are deleted once they are more than 24 hours old. Cleanup runs at startup and then hourly in the background. If the sample campaign is missing, it is re-seeded.
   - **Banner:** "Public demo · data resets daily · live runs left today: N".
   - **Allowed hosts:** come from `SIGNALOPS_ALLOWED_HOSTS` (comma-separated). They default to the current localhost list when unset.
   - **Error wording:** the same-origin write-protection message no longer says "local address".
5. **Seller profiles:**
   - Replace the Kong-specific `products.json`, `PERSONAS` in `agents.py` and the Kong wording in the discovery prompt (`providers.py:893`) with a **seller profile** JSON: seller name, website, a one-line description, competitor and self domains to exclude from discovery, and products. Each product carries the existing product fields plus its personas (roles).
   - Ship `signalops/sellers/kong.json`, which reproduces current behaviour exactly, and a second, clearly fictional example in a different category whose products map to the same ten signal types, such as an observability or platform-engineering vendor.
   - **Each campaign picks a seller profile** in a new `seller_profile` field. Existing campaigns default to `kong`. The campaign form gets a selector, and Settings lists the profiles and their products.
   - `SIGNALOPS_SELLER_DIR` can point to a folder of extra profiles. `SIGNALOPS_PRODUCT_CATALOG` is removed, and the README documents the replacement.
6. **Deploy:** deploy the image to a public host with `SIGNALOPS_PUBLIC=1`. The Tavily and OpenAI keys are host secrets. Add a "Live demo" link and a short "Deploying" section to the README.

## Non-goals

- User accounts, workspaces, Postgres (Phase 3).
- Accuracy testing (Phase 2).
- CRM, Slack and scheduling (Phase 4).
- Any change to the signal rules, scoring or drafting logic beyond reading products and personas from the profile.
- A front-end rewrite.
- Users creating or editing seller profiles in the UI. Profiles are files in Phase 1, and a UI editor can come in Phase 3 with workspaces.

## Anti-goals (a failure even if it works)

- **Committing secrets:** `.env`, keys or the local database end up in git or in the image.
- **Surprise costs:** a public link that can run up unbounded Tavily or OpenAI spend.
- **Broken local workflow:** the local experience gets worse. With `SIGNALOPS_PUBLIC` unset, the app behaves exactly as today. All existing 46 tests still pass (updated only where the Kong catalog moved).
- **An unverified public demo:** a demo link that is slow or broken with nobody noticing. The health check and CI must be green before the README advertises the link.

## Constraints

- Keep the current stack: Python 3.11, FastAPI, Pydantic, SQLite, browser-native JS with no build step, pytest plus Playwright.
- SQLite on the host must survive restarts, so use a small persistent volume. If the host has no volume, the app re-seeds the sample at startup, which is acceptable for a demo.
- The host should be always-on or wake quickly. A cold start of a minute or more defeats the "recruiter clicks" goal.

## Approaches considered (whole project)

- **A. Grow the current app (chosen).** Keeps all working code and tests, and each phase ships something visible.
- B. Rebuild the front end in React or Next.js. Rejected: it costs weeks of rework for little value to a GTM Engineer reviewer.
- C. Build the GTM layer only in no-code tools (n8n or Clay). Rejected as the main path, because less of the work would be the author's own. A small n8n or Clay example comes in Phase 5.

Public access options considered: open with limits (**chosen**), visitors' own keys (recruiters wouldn't use it), invite code (adds friction).

## Decided by the author

- Target role: GTM Engineer. Approach A. Phase order 1 to 5.
- Public link: anyone can run live research, with per-visitor and site-wide daily limits.

## Calls made by the supervisor (open to correction)

- Limits of 3 per visitor and 30 per site per day. Visitor IPs are stored only as hashes.
- Daily cleanup and the "Public demo" banner stand in for workspaces until Phase 3.
- Seller profiles are chosen per campaign, which sets up per-client workspaces for agencies later.
- The second example seller is fictional, to avoid implying any affiliation.

### Settled after the architect review

- **Limits cover every paid action, not only runs.** In public mode, a single shared check (a FastAPI dependency) counts any live-mode action that can call Tavily or the model: run, retry, and `POST /api/campaigns/{id}/import` on a live campaign. Offline demo actions are not counted.
- **Shared public data, with guard rails:**
  - Each campaign records the hash of the visitor who created it.
  - In public mode, only that visitor can run, cancel, import into, or edit, approve or regenerate drafts on their own campaigns.
  - Everyone can edit and approve drafts on the sample campaign, which the daily reset restores.
  - `POST /api/demo/reset` is disabled in public mode, because the cleanup task re-seeds the sample.
- **Concurrency:**
  - The rule of one active run for the whole site becomes **one active run per campaign**, with a **site-wide cap of 3 concurrent runs** (`SIGNALOPS_MAX_CONCURRENT_RUNS`).
  - Above the cap, the API returns 429 "The demo is busy, try again in a minute", so a recruiter isn't blocked by another visitor.
  - Locally the cap defaults to 1, which keeps today's behaviour.
- **Kong compatibility is judged by the existing tests.**
  - The discovery prompt, the competitor/self exclusions (`konghq.com` moves out of `NON_ACCOUNT_HOSTS` into the Kong profile) and the discovery search topics are all built from the profile. The generic publisher and big-tech blocklist stays in code.
  - The persona fallback uses the profile's first product, not a hard-coded `gateway`.
  - The fictional seller defines its own discovery topics.
- **Counters survive restarts.** In public mode `SIGNALOPS_HASH_SALT` is required, and startup fails with a clear message without it. The usage table lives in the same SQLite file on the persistent volume.

### Hosting and repository (decided by the author, 2026-12-13)

- **Host:** Fly.io, with one small machine that auto-stops and auto-starts, a 1 GB volume for SQLite, and secrets for the API keys and the salt. The repo includes `fly.toml`. The author creates the Fly account and runs the login and secrets commands. Everything else is scripted and documented.
- **Address:** `https://signalops.sabarishraja.com`, set with a CNAME at Namecheap pointing to the Fly app, plus a certificate from `fly certs`. Allowed hosts: the subdomain, the `*.fly.dev` hostname and localhost.
- **Repository cleanup before going public:**
  - Move `INTERVIEW_GUIDE.md`, `DEMO_SCRIPT.md`, `PRODUCT_BRIEF.md`, `docs/IMPLEMENTATION_PLAN.md` and `PROJECT_TRACKER.md` to a private archive at `..\signalops-ai-private\`. The backstory is kept in the git-ignored `CLAUDE.local.md`.
  - Rewrite the README as a product page.
  - Keep `ARCHITECTURE.md` and update it.
  - Retake the screenshots once seller profiles land.
- **Public history:** publish a **new public GitHub repo with fresh history** made from the cleaned tree. The existing private repo stays untouched as the archive. No force-push.

## Left to the builder

- Exact profile JSON schema and file layout, keeping the Kong output byte-for-byte compatible in tests.
- How the cleanup loop is scheduled (asyncio task in lifespan).
- The CI caching strategy and Playwright install step.
- Dockerfile details (slim base, layer order).
