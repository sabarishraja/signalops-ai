# Phase 1 Foundation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make SignalOps public, tested and seller-agnostic: CI, a container, seller profiles, a rate-limited public mode and Fly.io deploy files.

**Architecture:** Same single FastAPI process and SQLite file. Seller profiles are JSON files loaded at startup and chosen per campaign. Public mode is one config object (`signalops/public.py`) read in the lifespan; it adds a usage table, a visitor hash, ownership checks, a concurrency cap and an hourly cleanup task. With `SIGNALOPS_PUBLIC` unset nothing changes.

**Tech Stack:** Python 3.11, FastAPI, Pydantic 2, SQLite, vanilla JS, pytest + Playwright, GitHub Actions, Docker, Fly.io.

**Spec:** `docs/superpowers/specs/2026-12-12-phase1-foundation-design.md`

## Global Constraints

- Stack stays: Python 3.11, FastAPI, Pydantic, SQLite, browser-native JS with no build step, pytest plus Playwright.
- With `SIGNALOPS_PUBLIC` unset, the app behaves exactly as today. All existing 46 tests still pass, changed only where the Kong catalog moved.
- No secrets, `.env` or local database in git or in the image.
- Env names, verbatim: `SIGNALOPS_PUBLIC`, `SIGNALOPS_VISITOR_DAILY_RUNS` (default 3), `SIGNALOPS_SITE_DAILY_RUNS` (default 30), `SIGNALOPS_TRUST_PROXY`, `SIGNALOPS_HASH_SALT`, `SIGNALOPS_ALLOWED_HOSTS`, `SIGNALOPS_MAX_CONCURRENT_RUNS` (default 1 locally, 3 in public mode), `SIGNALOPS_SELLER_DIR`. `SIGNALOPS_PRODUCT_CATALOG` is removed.
- Banner copy: `Public demo · data resets daily · live runs left today: N`.
- Busy copy: `The demo is busy, try again in a minute.` (HTTP 429).
- Each task ends with `ruff check .`, `mypy signalops`, `node --check web/*.js` and `pytest -q` green.

## Review Focus

1. **Spoofed `X-Forwarded-For`.** A visitor who sends their own header must not get fresh limits. Fly appends the real client IP, so use the **rightmost** entry. Test in Task 6: `test_spoofed_forwarded_for_uses_rightmost_entry`.
2. **A failed enqueue must not use up a run.** A 409/429 from `enqueue` must leave the counter unchanged. Test in Task 6: `test_conflicting_run_is_not_charged`.
3. **Cleanup during an active run.** Cleanup must skip campaigns with a queued or running run. Test in Task 7: `test_cleanup_skips_active_campaigns`.
4. **Old local databases.** An existing SQLite file has the old site-wide `active_run` index, and campaigns without `seller_profile` or `owner`. Startup must migrate the index, and old payloads must load with defaults. Test in Task 5: `test_old_active_run_index_is_replaced`.
5. **Unknown seller id.** Creating a campaign with a `seller_profile` that is not loaded returns 422 instead of failing later in a run. Test in Task 3: `test_unknown_seller_profile_is_rejected`.

---

### Task 1: CI workflow

**Files:**
- Create: `.github/workflows/ci.yml`
- Modify: `README.md` (badge under the title)

- [ ] **Step 1:** Write `ci.yml`, triggered `on: [push, pull_request]`. Job `test` on `ubuntu-latest`: checkout, `actions/setup-python@v5` with 3.11 and `cache: pip`, `pip install -r requirements-dev.txt`, `python -m playwright install --with-deps chromium`, `ruff check .`, `mypy signalops`, `for f in web/*.js; do node --check "$f"; done`, `pytest -q`.
- [ ] **Step 2:** Add the badge `[![CI](https://github.com/sabarishraja/signalops-ai/actions/workflows/ci.yml/badge.svg)](https://github.com/sabarishraja/signalops-ai/actions/workflows/ci.yml)`. Update the owner/repo when the fresh public repo is created.
- [ ] **Step 3:** Run the same commands locally. Expected: all green.
- [ ] **Step 4:** Commit `ci: run lint, types, JS checks and tests on every push`.

### Task 2: Container

**Files:**
- Create: `Dockerfile`, `.dockerignore`
- Modify: `.github/workflows/ci.yml` (job `docker`: `docker build -t signalops .`)

- [ ] **Step 1:** Write the `Dockerfile`: `python:3.11-slim`, install `requirements.txt` only, copy `signalops/` and `web/`, `ENV SIGNALOPS_DB=/data/signalops.sqlite3 PORT=8080`, create `/data` owned by a non-root `app` user, `USER app`, `HEALTHCHECK` with python `urllib` on `http://127.0.0.1:${PORT}/api/health`, `CMD` as a shell form `uvicorn signalops.main:app --host 0.0.0.0 --port ${PORT} --proxy-headers`.
- [ ] **Step 2:** In `.dockerignore`, exclude `.env*` (keep `.env.example`), `.venv`, `data`, `*.sqlite*`, `.git`, caches, `tests`, `docs`, `CLAUDE.local.md`, `.oversight`.
- [ ] **Step 3:** `docker build -t signalops .`, then `docker run -d -p 8080:8080 signalops` and `curl localhost:8080/api/health`. Expected: `{"status":"ok",...}`. Then `docker run --rm signalops ls -a /app` shows no `.env` or `data`.
- [ ] **Step 4:** Commit `build: add Dockerfile and build it in CI`.

### Task 3: Seller profiles (backend)

**Files:**
- Create: `signalops/sellers.py`, `signalops/sellers/kong.json`, `signalops/sellers/lumen.json`, `tests/test_sellers.py`
- Delete: `signalops/products.json`
- Modify: `signalops/models.py`, `signalops/agents.py:142-185`, `signalops/providers.py` (`load_products`, `NON_ACCOUNT_HOSTS`, `is_non_account`, `discovery_queries`, `extract_companies`), `signalops/workflow.py`, `signalops/main.py` (`load_workflow`, `settings`, `create_campaign`), `tests/test_agents.py`, `README.md`

**Interfaces:**
- Produces in `models.py`:
  - `PersonaTemplate(Record)`: `role, responsibilities, priorities, concerns, angle: str`.
  - `Product` gains `personas: list[PersonaTemplate] = []`.
  - `SellerProfile(Record)`: `id: str`, `name: str`, `website: str`, `description: str`, `exclude_domains: list[str]`, `discovery_topics: str` (the default topics string), `discovery_queries: list[str]` (templates with `{who}`, `{where}`, `{topics}`), `competitor_hint: str` (the phrase in the extraction prompt), `products: list[Product]`.
  - `CampaignInput.seller_profile: str = "kong"`.
  - `Settings` gains `sellers: list[SellerProfile]`. `products` stays, holding the `kong` profile's products, so the old UI works.
- Produces in `sellers.py`: `load_sellers(extra_dir: Path | None = None) -> dict[str, SellerProfile]`. It loads `signalops/sellers/*.json` and then `extra_dir/*.json`, and applies today's `load_products` checks (unique ids and names, public URLs) to each profile. It raises `ValueError` on duplicate profile ids.
- `Workflow.__init__(store, sellers: dict[str, SellerProfile], live, model, max_concurrent: int = 1)`. `Workflow.seller(campaign) -> SellerProfile` replaces `self.products`.
- `agents.recommend_personas(account: Account, products: list[Product]) -> list[Persona]`. Roles come from the recommended product's `personas`, falling back to `products[0].personas`. The CTO fallback when nothing is recommended stays.
- `providers.is_non_account(domain: str, exclude: Iterable[str] = ()) -> bool`. `LiveResearch.discovery_queries(campaign, seller: SellerProfile)`. `OpenAIClassifier.extract_companies(hits, campaign, seller)`. The live provider receives the seller from the workflow.

- [ ] **Step 1: Write the failing tests** in `tests/test_sellers.py`:
  - `test_kong_profile_matches_legacy_catalog`: the `kong` products' fields, minus `personas`, equal the old `products.json` rows (inline the four ids and names). Persona roles for `gateway` are `["API Platform Lead", "Director of Platform Engineering"]`.
  - `test_kong_discovery_queries_are_unchanged`: for a campaign with `industry="fintech"`, the queries equal the five current strings, starting with `"fintech companies announce launch of generative AI features or AI agents"`.
  - `test_kong_extraction_prompt_is_unchanged`: the system prompt sent to the mocked `_provider_post` contains `"hyperscale cloud providers, and API gateway vendors such as Kong."`.
  - `test_konghq_excluded_only_for_kong`: `is_non_account("konghq.com", kong.exclude_domains)` is True, and `is_non_account("konghq.com")` is False.
  - `test_lumen_profile_maps_to_known_signal_types`: every category in `lumen` is a key of `agents.RULES`, and its name contains "fictional".
  - `test_extra_seller_dir_and_duplicate_ids`: a tmp dir profile loads, and a duplicate id raises `ValueError`.
  - `test_unknown_seller_profile_is_rejected` (API): `POST /api/campaigns` with `seller_profile="nope"` returns 422.
  - `test_persona_fallback_uses_first_product`: a recommendation with an unknown `product_id` gets `products[0]`'s roles.
- [ ] **Step 2:** Run `pytest tests/test_sellers.py -q`. Expected: failures (import errors).
- [ ] **Step 3:** Implement. Move `products.json` plus `PERSONAS` into `kong.json`, with `exclude_domains: ["konghq.com"]`, `competitor_hint: "API gateway vendors such as Kong"`, `discovery_topics: "AI, APIs and platform engineering"` and today's five query templates. Remove `konghq.com` from `NON_ACCOUNT_HOSTS`. Write `lumen.json` for "Lumen Telemetry (fictional example)", an observability and platform-engineering vendor. It has three products over the same ten categories, with personas, its own queries and topics, and `competitor_hint: "observability and monitoring vendors"`. `main.load_workflow` reads `SIGNALOPS_SELLER_DIR`. `create_campaign` returns 422 `"Unknown seller profile."` when the id isn't loaded. Update `tests/test_agents.py` to use `load_sellers()["kong"].products`.
- [ ] **Step 4:** Run `pytest -q`. Expected: all pass (46 old tests plus the new ones).
- [ ] **Step 5:** Replace the `SIGNALOPS_PRODUCT_CATALOG` text in the README with `SIGNALOPS_SELLER_DIR` and the profile format. Commit `feat: seller profiles replace the Kong product catalog`.

### Task 4: Seller profiles (UI)

**Files:**
- Modify: `web/app.js` (campaign form), `web/workspace.js` (`settingsPage`, campaign card), `tests/test_browser.py`

- [ ] **Step 1: Write the failing browser test** `test_campaign_uses_selected_seller_profile`. In the new-campaign form, select `Lumen Telemetry (fictional example)`. The product-focus options switch to Lumen's products. Create the campaign. The campaign card shows the seller name. Settings lists both profiles with their products.
- [ ] **Step 2:** Run it. Expected: FAIL (no seller select).
- [ ] **Step 3:** Add a `seller_profile` select from `state.settings.sellers`, defaulting to `kong`. On change, rebuild the product-focus options from that seller's products. Show the seller name on the campaign card. In Settings, add one panel per profile listing its products.
- [ ] **Step 4:** Run `pytest -q`. Expected: all pass.
- [ ] **Step 5:** Commit `feat: choose a seller profile per campaign`.

### Task 5: Per-campaign runs and the concurrency cap

**Files:**
- Modify: `signalops/store.py` (`SCHEMA`, `initialize`), `signalops/workflow.py` (`enqueue`, new `SiteBusy`), `signalops/main.py` (`seed_demo`, exception handler), `tests/test_api.py`

**Interfaces:**
- `class SiteBusy(WorkflowConflict)`, raised by `enqueue` when active runs ≥ `max_concurrent`.
- Handler: in public mode → 429 `The demo is busy, try again in a minute.`; locally → 409 `A campaign is already running. Wait or cancel it before starting another.` (today's text).

- [ ] **Step 1: Write the failing tests:**
  - `test_two_campaigns_can_run_under_the_cap`: a `Workflow` with `max_concurrent=2` enqueues runs for two campaigns without executing them. A second enqueue on the same campaign raises `WorkflowConflict`.
  - `test_cap_reached_raises_site_busy`: with `max_concurrent=1`, a second campaign raises `SiteBusy`.
  - `test_old_active_run_index_is_replaced`: create a DB with the old `CREATE UNIQUE INDEX active_run ON runs((1)) WHERE ...`, run `Store.initialize()`, and check `sqlite_master` has `active_run_per_campaign` and not `active_run`.
- [ ] **Step 2:** Run them. Expected: FAIL.
- [ ] **Step 3:** In the schema, use `CREATE UNIQUE INDEX IF NOT EXISTS active_run_per_campaign ON runs(campaign_id) WHERE status IN ('running','queued')`. `initialize` runs `DROP INDEX IF EXISTS active_run` first. `enqueue` counts active runs inside its write transaction before inserting. `seed_demo` checks only for active runs on sample campaigns.
- [ ] **Step 4:** Run `pytest -q`. Expected: all pass.
- [ ] **Step 5:** Commit `feat: one active run per campaign with a site-wide cap`.

### Task 6: Public mode (limits, identity, ownership)

**Files:**
- Create: `signalops/public.py`, `tests/test_public.py`
- Modify: `signalops/models.py` (`Campaign.owner: str | None = None`), `signalops/store.py` (`usage` table), `signalops/main.py`, `.env.example`

**Interfaces (all in `public.py`):**
- `@dataclass PublicConfig`: `enabled: bool`, `visitor_daily: int`, `site_daily: int`, `trust_proxy: bool`, `salt: str`, `max_concurrent: int`. `from_env() -> PublicConfig` raises `RuntimeError("SIGNALOPS_HASH_SALT is required when SIGNALOPS_PUBLIC=1.")` when public and the salt is unset. Without public mode it uses a random salt.
- `allowed_hosts() -> list[str]` reads `SIGNALOPS_ALLOWED_HOSTS`, defaulting to `["127.0.0.1", "localhost", "[::1]", "testserver"]`.
- `visitor_hash(request: Request, config: PublicConfig) -> str` returns SHA-256 of `salt + ip`. With `trust_proxy`, the IP is the rightmost `X-Forwarded-For` entry; otherwise it's `request.client.host`.
- `class LimitExceeded(Exception)` carries a message.
- `remaining(connection, config, visitor) -> int`: the minimum of visitor and site remaining for the UTC day.
- `check(connection, config, visitor) -> None` raises `LimitExceeded` with `"You have used today's {n} live runs. Try the offline demo, or come back tomorrow."` or `"The public demo has reached today's live-run limit. Try the offline demo, or come back tomorrow."`.
- `charge(connection, config, visitor) -> None` upserts `(day, visitor)` and `(day, '*')`.
- Usage table: `CREATE TABLE IF NOT EXISTS usage (day TEXT NOT NULL, visitor TEXT NOT NULL, count INTEGER NOT NULL, PRIMARY KEY(day, visitor))`.
- `main.py`: `app.state.public` is set in the lifespan. A helper `paid_action(request, campaign)` runs before run, retry and import when public and `campaign.mode == "live"`: it checks, and the handler calls `charge` only after enqueue or import succeeds. A helper `require_owner(request, campaign)` gives 403 `"Only the visitor who created this campaign can change it."` when public, the campaign isn't the sample and the owner differs. It applies to run, retry, cancel, import and draft edit/approve/regenerate. `create_campaign` stores `owner`. `POST /api/demo/reset` returns 403 `"The public demo resets itself daily."` in public mode. `GET /api/public` returns `{"enabled": bool, "live_runs_left": int | null}`. `LimitExceeded` maps to 429. The cross-origin message becomes `"Use this application from its own address to change data."`. `TrustedHostMiddleware` uses `allowed_hosts()`.

- [ ] **Step 1: Write the failing tests** in `tests/test_public.py`, using a `public_client` fixture with `SIGNALOPS_PUBLIC=1`, `SIGNALOPS_HASH_SALT=test`, `SIGNALOPS_VISITOR_DAILY_RUNS=2`, `SIGNALOPS_SITE_DAILY_RUNS=3` and `LiveResearch.discover`/`research` monkeypatched to return fixture data:
  - `test_public_mode_requires_salt`: `PublicConfig.from_env()` raises without the salt.
  - `test_visitor_limit_returns_429_and_offline_is_unlimited`: two live runs succeed, the third gets 429 with "live runs". Demo runs still succeed.
  - `test_site_limit_across_visitors`: with `TRUST_PROXY=1` and three different `X-Forwarded-For` values, the fourth live run gets 429 "public demo".
  - `test_spoofed_forwarded_for_uses_rightmost_entry`: `"1.1.1.1, 9.9.9.9"` and `"2.2.2.2, 9.9.9.9"` count as the same visitor.
  - `test_conflicting_run_is_not_charged`: a second run on an active campaign gets 409, and `/api/public` still shows the same `live_runs_left`.
  - `test_only_owner_changes_campaign_but_sample_is_shared`: another visitor gets 403 on run and draft approve. Anyone can edit a sample draft.
  - `test_demo_reset_disabled_in_public_mode`: 403.
  - `test_ip_is_stored_hashed`: the raw IP string does not appear in any `usage` row or campaign payload.
  - `test_local_mode_unchanged`: `/api/public` returns `{"enabled": false, "live_runs_left": null}`.
- [ ] **Step 2:** Run them. Expected: FAIL.
- [ ] **Step 3:** Implement as specified. Document the new env vars in `.env.example`.
- [ ] **Step 4:** Run `pytest -q`. Expected: all pass, and the existing cross-origin test is updated for the new wording.
- [ ] **Step 5:** Commit `feat: public mode with per-visitor and site-wide live-run limits`.

### Task 7: Daily cleanup and the public banner

**Files:**
- Modify: `signalops/public.py` (`cleanup`), `signalops/main.py` (lifespan task), `web/app.js`, `web/app.css`, `tests/test_public.py`, `tests/test_browser.py`

**Interfaces:**
- `cleanup(workflow: Workflow, now: datetime | None = None) -> int` deletes non-sample campaigns created more than 24 h ago with no queued or running run (cascade removes accounts, drafts and runs). It deletes usage rows older than 2 days, re-seeds the sample when missing, and returns the number of deleted campaigns. The lifespan runs it at startup, then every hour via `asyncio.to_thread` in a task it cancels on shutdown. This only happens in public mode.

- [ ] **Step 1: Write the failing tests:** `test_cleanup_removes_old_campaigns_and_reseeds_sample`, `test_cleanup_skips_active_campaigns` and the browser test `test_public_banner_shows_runs_left` (server started with public env: the banner text matches `Public demo · data resets daily · live runs left today: 3`, and the Reset-demo control is hidden).
- [ ] **Step 2:** Run them. Expected: FAIL.
- [ ] **Step 3:** Implement. The UI fetches `/api/public` with the other startup requests, renders the banner at the top of the main area, refreshes it after each run, and shows 429 messages through the existing error display.
- [ ] **Step 4:** Run `pytest -q`. Expected: all pass.
- [ ] **Step 5:** Commit `feat: daily public-demo cleanup and banner`.

### Task 8: Deploy files and product README

**Files:**
- Create: `fly.toml`
- Modify: `README.md`, `ARCHITECTURE.md`

- [ ] **Step 1:** Write `fly.toml`:
  - `app = "signalops"` and `primary_region = "ord"`.
  - `[build]` uses the Dockerfile.
  - `[env]`: `SIGNALOPS_PUBLIC="1"`, `SIGNALOPS_TRUST_PROXY="1"`, `SIGNALOPS_MAX_CONCURRENT_RUNS="3"`, `SIGNALOPS_ALLOWED_HOSTS="signalops.sabarishraja.com,signalops.fly.dev,localhost,127.0.0.1"`.
  - `[[mounts]]`: `source="signalops_data"`, `destination="/data"`.
  - `[http_service]`: `internal_port=8080`, `force_https=true`, `auto_stop_machines="stop"`, `auto_start_machines=true`, `min_machines_running=0`.
  - An `[[http_service.checks]]` GET on `/api/health`.
  - `[[vm]]` with `memory="512mb"`.
- [ ] **Step 2:** Rewrite the README as a product page:
  - The pitch: "Every line in your outreach traces to a source."
  - Who it's for, how it works, and the seller profiles.
  - Running locally, configuration, and a "Deploying" section listing the author's commands: `fly launch --no-deploy`, `fly volumes create signalops_data --size 1`, `fly secrets set SIGNALOPS_HASH_SALT=… TAVILY_API_KEY=… OPENAI_API_KEY=…`, `fly deploy`, `fly certs add signalops.sabarishraja.com`, and the Namecheap CNAME `signalops` → `signalops.fly.dev`.
  - The "Live demo" link waits until the health check is green.
- [ ] **Step 3:** Update `ARCHITECTURE.md` for seller profiles, public mode and the concurrency cap.
- [ ] **Step 4:** Run the full checks and the Docker build. Commit `docs: product README, deploy guide and fly.toml`.

**Left to the author:** create the Fly account, log in, set the secrets, deploy, set the DNS record and create the fresh public GitHub repo. Retake the screenshots after Task 4.
