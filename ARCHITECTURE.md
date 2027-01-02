# SignalOps AI architecture

## System and workflow

The browser serves one sales-research workspace. FastAPI validates input and serves browser assets, read APIs and workflow commands, on loopback locally or behind a proxy in public demo mode. SQLite persists current artifacts and an execution history. Demo data is available immediately. Provider access is opt-in per campaign.

```mermaid
flowchart LR
    User[Browser] -->|Same-origin JSON| API[FastAPI]
    API -->|Start or retry| Workflow[Python workflow]
    User -->|Read and poll| API
    API --> DB[(SQLite)]
    Workflow --> DB
    Workflow --> Provider{Research mode}
    Provider -->|Demo| Fixtures[Simulated public sources]
    Provider -->|Live| Sources[Permitted public pages and optional Tavily]
    Sources -->|Optional classification| Model[OpenAI-compatible model]
    Workflow --> Catalog[Validated seller profiles JSON]
```

```mermaid
flowchart TD
    Campaign[Campaign created] --> Discover[Discover or import]
    Discover --> Research[Store source evidence]
    Research --> Signals[Classify signals linked to evidence]
    Signals --> Products[Match products and disqualifiers]
    Products --> Personas[Recommend roles and questions]
    Personas --> Writer[Writer agent drafts six channels]
    Writer --> Checker[Fact-checker attributes every line]
    Checker -->|Unsupported lines or critical issues, once| Writer
    Checker --> QA[Final independent rule check]
    QA --> Prioritize[Score and recommend next action]
    Prioritize --> Review[Human review]
    Review -->|Edit clears approval| QA
    Review -->|Approve current passing version| Export[Export]
```

| Runtime agent | Structured output |
| --- | --- |
| Account Discovery | Candidates, normalized domains, discovery rationale and source leads |
| Company Research | Dated source records, excerpts and research gaps |
| Buying Signal | A category and supporting evidence IDs, context, confidence and possible implications |
| Product Matching | A catalog item, signal IDs, a problem hypothesis, business value, questions and disqualifiers |
| Persona Intelligence | Roles, responsibilities, priorities, concerns and questions |
| Outreach Generation (agent crew) | Channel drafts written by the Writer, with line attribution from the Fact-checker and an agent trace |
| Quality Assurance | Final rule check: review status, score, issues, evidence, suggestions and line-by-line sources |
| Strategy and Prioritization | Deterministic score breakdown, priority, research gaps and next action |

Signals come in two kinds. Technical signals (AI launches, API expansion, migrations) say what a seller might help with. Timing signals (funding, new leaders, compliance programs, expansion, acquisitions) say why now. A timing signal counts toward the score, and drives a product match only when a product lists it. When it does not, the handoff note still names it as the reason to reach out now.

Stage results are typed. Research text is input data. The workflow chooses the next stage, and models have no tool-execution interface.

### Grounds, marks and near misses

A signal keeps `grounds`: for each source, the sentence it rests on and whether a rule, a model, both, a sample label or a scout found it. A model's quote counts only if the whole sentence around it is not a plan, a hedge or, for timing signals, about someone else (`agents.fair_sentence`). Two more checks apply to the rules and the model alike: a launch or business event published over a year ago (`OLD_NEWS_DAYS`), and a sentence that opens with a large vendor's own news, do not count. A press release without a date is dated by its own dateline (`providers.dateline`). The model gets each category's meaning (`agents.MEANINGS`), and its quote counts only if the sentence mentions the category's subject (`agents.SUBJECT`). `agents.near_misses` keeps sentences that matched a rule and were turned down, with the reason. A person's mark lives in `signal_verdicts` with the sources the signal cited at the time. A signal marked wrong is dropped from the next run until it cites a source that is not among them, and the drafts are written again. Independently, the final check takes back the approval of any draft with an unsupported line that nobody confirmed.

### Scouts: agents a workspace makes

`signalops/scouts.py` runs them. A scout is data, not code: a name, phrases, the kinds of source it reads, points and a topic. It gets its own step between Research and Signals, reads only stored evidence, and returns `Finding`s.

- **Phrases** are escaped into one pattern, so nobody can supply a regular expression.
- **A model** gets one call for each account, in live campaigns. Every quote must stand word for word in the source, or it is dropped.
- **Hedges** are judged more strictly than for the built-in rules, because the phrases are looser. The built-in rules are pinned by the evals and unchanged.
- **The topic** needs at least two words. The Fact-checker accepts a line that names a found signal's topic, so one common word would vouch for too much.
- **Limits:** 20 in a workspace and 5 in a campaign.
- **Marks as a test set:** a mark on a scout's signal stores the full sentence it judged (`Verdict.sentences`). `POST /api/scouts/{id}/check` runs an edit's phrases and the saved version's over those sentences (`scouts.check_marks`). It calls no model, saves nothing and never blocks a save.
- **Monitoring:** the first check with a new or edited scout is a baseline for that scout and raises no alert.

`signalops/roster.py` describes every agent and counts its work from stored steps, drafts and marks. Nothing is estimated. Model calls, tokens and searches are metered for each step in `providers.py`.

### Where agents look

Each account keeps the `visits` of its latest research: the address, the kind of place and the outcome (`read`, `nothing`, `refused` or `failed`), without page text. They are kept when research fails too.

- **Robots rules:** a page they refuse is not read through the search provider either. Other failures still can be.
- **Job boards:** `signalops/jobs.py` recognises Greenhouse, Lever and Ashby links on the company's own pages, opening one careers page if needed, and calls the vendor's public API once. Up to two roles are stored.
- **LinkedIn** addresses are refused as input, and dropped from every search result.

### The outreach crew

`signalops/crew.py` runs a bounded two-agent loop for each account, and the workflow stays the orchestrator:

1. The Writer drafts all six channels.
2. The Fact-checker runs the rule checks and attributes every line. A line is `evidence` when it carries a signal topic and claims little more, or overlaps an owned excerpt, `seller` when it restates the recommended product's profile text, `ask` when it is a question or framing, and `unsupported` otherwise.
3. If any line is unsupported or any critical issue remains, the Writer revises the flagged channels once, and the better round is kept.

For live campaigns with a model, the Writer is the model. It sees evidence under short references (E1, E2 and so on), and any id the account doesn't own is dropped. The model also acts as a second fact-checker, which can only downgrade a line. The Writer copies the seller's own sentences about the problem and the product (`pitch`), because a reworded claim can trace and still say the opposite. After the last round, `_replace_untraced` swaps a channel that still has an unsupported line or a critical issue for its template, and the trace names it.

A name is not support: naming a product or a topic does not vouch for whatever else the line says (`_only_names`). The front page runs the same rules on a visitor's own line through `POST /api/try-line` (`signalops/tryline.py`), which is open to everyone, stores nothing and calls no provider.

When the subject is the only untraced line of a model's email, only the subject is replaced (`crew._retitle`). The model checker does not judge a line that repeats a sentence of its source word for word (`crew.repeats`).

**Writing rules** (`signalops/style.py`) are checked by code after the Fact-checker. Broken rules go into the review's `issues` with the prefix `Writing rule:`, which holds the draft and joins the Writer's feedback. `_quality` compares facts first, so style only decides between rounds that are otherwise equal. `PUT /api/writing-rules` saves a workspace's set in `writing_rules` and checks its waiting drafts again in the same transaction, without labelling their lines again. Approval reads the current rules in its own transaction. Drafts that are already approved are not held to rules made later. A demo visitor's rules never change the shared sample.

The budget is two rounds, so at most four model calls per account. Any model error hands that turn to the template writer or the rule checker, and the trace records it. Every agent turn is stored on its step as `trace` and shown in Agent Activity. The Quality stage re-runs the rules independently and keeps the model's downgrades for unchanged lines, as do human edits. UI progress comes from persisted run and step records polled by the client. A run can preserve completed results when a stage fails, and cancelled work stops at a stage boundary. Run records include timestamps, durations, attempts and human-readable summaries.

## Data model

```mermaid
erDiagram
    CAMPAIGN ||--o{ ACCOUNT : contains
    CAMPAIGN ||--o{ AGENT_RUN : starts
    AGENT_RUN ||--o{ AGENT_STEP : records
    ACCOUNT ||--o{ EVIDENCE : stores
    ACCOUNT ||--o{ BUYING_SIGNAL : identifies
    BUYING_SIGNAL }o--o{ EVIDENCE : cites
    ACCOUNT ||--o{ PRODUCT_RECOMMENDATION : receives
    PRODUCT ||--o{ PRODUCT_RECOMMENDATION : defines
    PRODUCT_RECOMMENDATION }o--o{ BUYING_SIGNAL : cites
    ACCOUNT ||--o{ PERSONA : suggests
    ACCOUNT ||--o{ OUTREACH_DRAFT : prepares
    OUTREACH_DRAFT ||--|| QUALITY_REVIEW : receives
    ACCOUNT ||--o{ OUTCOME : records
    ACCOUNT ||--o| ACCOUNT_SCORE : receives
    ACCOUNT ||--o| RECOMMENDED_ACTION : receives
```

Core records live in SQLite tables for campaigns, accounts, drafts, runs and steps. Evidence, signals, recommendations, personas, scores and actions are typed JSON inside their parent rows. Quality review lives with the draft. Seller profiles (products and personas) are version-controlled JSON, plus an optional operator-supplied folder. Foreign keys connect the primary records. A unique campaign/domain key enforces deduplication, and a unique account/channel key keeps one current draft per channel. First launch creates tables idempotently. For production, use explicit migration versions and append-only review history.

### Workspaces

A workspace owns campaigns and generated seller profiles. Everything else (accounts, drafts, runs, steps, watches, alerts, CRM syncs) belongs to a campaign and follows it. `campaigns` and `seller_profiles` carry an indexed `workspace_id` column, and `workspaces` holds the local ones. Databases created before workspaces are migrated in place on startup: rows without an owner go to `default`, and a visitor's rows go to that visitor's workspace.

Each request resolves a `Scope` in `access.py`:

- **Locally,** from the `X-SignalOps-Workspace` header (each dashboard tab sends its own), then `?workspace=` (download links), then the `signalops_workspace` cookie (the last choice, for a new tab), then `default`. An unknown id is 404. A campaign whose generated profile is missing from its workspace fails with a clear error instead of researching for another seller.
- **In public mode,** from the visitor's hash (`visitor-` plus 24 hex characters). The header and cookie are ignored, and the sample stays visible to everyone. Its drafts can't be changed (`require_changeable_draft`), and it leaves a visitor's review queue once they have a sample campaign of their own.

Every read filters by the scope's campaign ids, and every lookup of a single record outside the scope answers 404, so other workspaces' records are indistinguishable from missing ones. Deleting a workspace deletes its campaigns, whose foreign-key cascades remove the rest, and is refused while one of its runs is queued or running. Monitoring stays a single server-wide loop.

### Accounts and access

Off unless `SIGNALOPS_ACCOUNTS=1`. `access.py` is the only place that decides who may do what:

1. `gate`, a dependency of the whole app, runs before any route and before its body is read. On a private server it answers 401 without a session or an API key. For a change, it resolves the scope or checks ownership, so a route added later is covered. A test walks every `/api/` route and checks both.
2. `identity` turns the session cookie or the `Authorization` header into roles by workspace. A wrong key is an error, never a fallback to the cookie or the public demo.
3. `scope_of` picks the workspace from those roles and refuses a viewer's changes. A named workspace outside them is 404.
4. `require_role` guards a workspace's own settings, people, keys and data.

Sign-in links, session ids and API keys are random values stored only as SHA-256 hashes. A link's token sits after the `#`, so servers and proxies never log it, and it is used in the same transaction that creates the session, so two uses cannot both succeed. Whether an address may sign in is checked again at that moment, which makes removing someone final. Asking for a link gives every address the same answer, and the mail goes out after the response.

`feedback` holds comments and requests for a change on drafts. Posting one is the only write a viewer's role allows (`VIEWER_MAY`). An unresolved request blocks approval inside the approval's own transaction, and a request on an approved draft withdraws the approval in the transaction that saves it.

`audit_events` is append-only as far as the app is concerned: deleting a workspace deletes its log, and deleting an account replaces that person's address in it. Draft changes write their event in the same transaction. Names are looked up when the log is read, so the log keeps no name of its own.

### Companies and the operator

With `SIGNALOPS_SIGNUPS=company` there is a level above workspaces. `workspaces.company_id` names the customer, and a new workspace joins the company of the one it was made from.

- **Registration** stores the answers beside a hashed sign-in link. Using the link creates the company, its first workspace and its owner in one transaction, so an address nobody controls registers nothing.
- **Company details** are one JSON row in `company_details`: industry, size, country, and the responsible person's name, title and account id. A company that registered before they were asked for has no row. They are not columns of `companies`, because the previous release inserts there by position. The registration route requires every field, while the stored `RegisterInput` allows gaps, so older registrations still complete. `GET` and `PUT /api/workspaces/{workspace_id}/company` read and change them, and only an owner of the main workspace may change them. `_forget_deleted_people` clears the name and title when that account is deleted, and again at startup.
- **Isolation** is the workspace scope as before. Company workspaces also lose the built-in seller profiles, and sample campaigns are refused.
- **Company owners** are the owners of the company's first (main) workspace. They own every workspace of it, only they can create another, and losing that place loses the rest. The main workspace cannot be deleted by itself, and its last owner cannot delete their account while others use any of the company's workspaces. Removing or demoting an owner also deletes the invitations they sent or hold.
- **Suspension** happens in `store.roles`, which leaves out a suspended company's workspaces, so every route refuses. API keys get 403, and scheduled checks cannot spend a run. The same transaction cancels the company's queued runs, returns them to the day and month in `runs.charged_on`, and sets `cancellation_requested` on running ones.
- **Use** is counted in `company_usage`, apart from the workspaces, so deleting one gives no runs back. When an account is deleted, `closed_allowances` keeps salted hashes of the company's domain and addresses with the live runs left that month, and a new registration that matches starts with no more than that.
- **Daily cap:** `Workflow.spend` also counts each live run in one `usage` row for the whole server, in the same transaction, and raises `ServiceFull` at `SIGNALOPS_SERVICE_DAILY_RUNS`. `return_live_run` undoes both counts.
- **Money:** `_provider_post` adds each answered call's estimated cost (`costs.py`) to the thread's meter, and the stage writes it to `spending` with its step, also when it failed. `Workflow.spend` raises `MoneySpent`, a `ServiceFull`, when the month plus $1 for each live run queued or running would pass the budget. `spending.owner` has no foreign key, so closing a company does not lower the total. Calls that never answered are not counted.
- **Measurements:** `measure.py` counts durations in fixed buckets in memory: requests in the HTTP middleware, waiting for a write in `Store.connect`, waiting and working runs in `Workflow`. `service_upkeep` adds them to `measures` every tick. They hold no path, person or company, and they are the numbers that decide when the plan's bigger moves are due.
- **Terms:** `terms.py` reads the operator's file at the start and escapes it for `/terms`. `terms_accepted` keeps the version, the time and the account id. The version travels in the stored registration only when there is one, so the previous release can still read registrations made without terms.
- **Contracts:** one JSON row per company in `company_contracts`, with the last reminder that was sent. `closing.tick` claims a reminder before it emails the operator, so none is repeated.
- **Closing:** `closings` holds the day a company is deleted and whether the operator asked. `closing.tick`, in the accounts upkeep, cancels its runs and calls `Store.close_company`, one transaction that deletes the workspaces, the company, and the people who are in no other workspace, but never the operator. A running stage raises `WorkspaceBusy`, and the next tick tries again. `Store.reclaim` then rebuilds the file with `VACUUM`, because SQLite leaves deleted text in free pages. `tests/test_closing.py` reads every table and the raw file to check that nothing is left.
- **Hunter:** `Integrations` drops a saved key while it is not allowed, so no route or run can use it.
- **The operator** is one address. `gate` closes `/api/operator/*` to everyone else, and `operator_routes.py` returns account facts, the company's details and counts only. Its changes are written to the company's audit logs as "SignalOps".
- **Queue:** `execute` claims a run only while fewer than `SIGNALOPS_MAX_CONCURRENT_RUNS` are running. Otherwise the run stays queued, and each finishing run starts the oldest one, chosen and claimed in one transaction. A retry joins the end (`runs.place`). Queued runs stay queued through a restart: `drain` starts them again, and they are not charged again. A company may have three runs queued or running.
- **Coming from the demo:** a visitor's workspace has no row in `workspaces`. `delete_left_visitors` deletes what such workspaces made once it is a day old, so switching a server from demo to service leaves nothing behind.
- **Webhooks** saved in the app are resolved and checked again before each delivery, and the connection goes only to the address that was checked. A delivery reads the status, never the body, and is cut off after five seconds. Deliveries wait in at most eight threads, so slow ones leave the rest of the server alone.
- **Slow servers:** `open_connection` in `providers.py` closes the socket at a deadline. Pages, webhooks and identity providers all use it, because a socket's own timeout restarts with every byte.

The design is in `docs/superpowers/specs/2026-12-25-company-service-design.md`, the limits in `2026-12-25-service-guard-design.md`, and the company details in `2026-12-29-registration-details-design.md`.

### Single sign-on

`oidc.py` speaks the protocol, `sso.py` holds the rules, and `sso_routes.py` the routes, which answer 404 outside service mode. Anyone can register a company and name a provider they control, so a valid ID token proves nothing on its own:

- **Domains:** the address must be in a domain approved for the same company (`company_domains`, one company for each domain). The operator approves one by hand, or the company proves it with a TXT record: `domain_codes` holds the code, `dns_lookup.py` reads DNS, and a code works once. The operator's own address is always refused.
- **Who sets it up:** owners of the company's first workspace (`Store.main_workspace`), because they own the company.
- **The sign-in:** `sso_states` holds hashes and the endpoints found by discovery. The nonce and PKCE verifier come from an HttpOnly cookie. A state is deleted when it is presented, and one from another browser fails.
- **The token:** RS256 or ES256 only, with a key from the provider's JWKS. `check_email_is_verified` explains the two exceptions: Entra ID, which sends no `email_verified`, and Google, whose one issuer covers personal accounts too.
- **Requests** use the pinned connection from `providers.py`, follow no redirects, and end after six seconds in total.
- **Requiring it** is checked in `Accounts.verify`, the one place an emailed link becomes a session. While the company is suspended, someone who also belongs to an active company may use a link, for a 24-hour session.

The designs are in `docs/superpowers/specs`: `2026-12-25-sso-design.md` and `2027-01-02-domain-proof-design.md`.

## Score and uncertainty

The rubric awards up to 100 points. Evidence confidence describes support for an observed signal. The score is a heuristic for ordering a seller’s research queue. It has no validated interpretation as a purchase or conversion probability.

| Dimension | Maximum | What it measures |
| --- | ---: | --- |
| Ideal customer profile | 25 | 10 for industry, 7 for geography and 8 for company size when known and in scope |
| Signal strength | 25 | Add fixed category weights of 6–10 for distinct account-backed signals, technical or timing, cap at 25 |
| Product relevance | 20 | 8 plus 4 per supporting signal for the top eligible product, cap at 20 |
| Signal recency | 15 | 15/10/5 points when the newest supporting publication is within 30/90/180 days, otherwise zero |
| Evidence quality | 10 | 3 per traceable source, cap at 10. This prototype approximates quality with source coverage |
| Persona clarity | 5 | 5 when a role maps to a product supported by a signal, otherwise zero |

High priority starts at 75 and medium at 50. Unknown or unsupported criteria reduce credit. Demo recency uses a fixed fixture date. The application records the points and explanation for each dimension so the reviewer can see which evidence moved the account up or down.

## Providers and reliability

The fixture provider returns local records labeled simulated. The live path can read public URLs and use optional search and classification providers. Public fetching checks robots rules, refuses redirects, pins the validated public IP while preserving the original HTTP host and TLS hostname, and limits each response to 1,500,000 bytes (`MAX_BYTES`). The local research path collects at most three company pages per account, and at most twelve sources in all with news, job posts and scout articles. Provider POSTs use a six-second timeout and can retry once on rate limits, server errors or network failures. The optional model acts as a second vote for rule-matched categories and must provide verbatim supporting quotes. Provider status is visible without exposing keys. Keep the browser open on Agent Activity to inspect partial results and retry interrupted or failed work. Draft updates and approval occur against persisted records. Editing a draft clears its previous approval.

The process uses short SQLite writes. Each campaign has at most one queued or running run, enforced by a partial unique index, and the site runs at most `SIGNALOPS_MAX_CONCURRENT_RUNS` at once (1 locally, 3 in public mode). Startup marks interrupted runs as failed so they can be recovered, except that a server for companies keeps its queue. Stable IDs and uniqueness constrain duplicate accounts and drafts. Observe run timestamps and attempts directly before diagnosing a slow stage.

## Accuracy evals and integrations

`signalops/evals.py` scores signal detection (precision and recall per category) and line attribution (accuracy and a confusion matrix) against labeled, fictional cases in `evals/`. The holdout set is never used for tuning. `tests/test_evals.py` fails CI when a score drops below `evals/baseline.json`.

`signalops/notify.py` posts each newly approved draft to an operator-configured HTTPS webhook. Slack URLs get a formatted message, and other URLs get JSON. A shared secret adds an HMAC signature. Delivery runs after the response, retries once and records its last status. It is turned off in public mode.

## Review, reports and exports

- `GET /api/review` lists accounts in scope with pending drafts and their evidence. The dashboard shows one draft at a time and approves through the same `POST /api/drafts/{id}/approve` as the Studio, so checks and integrations behave the same. Approval answers 409 while a line has no source, unless the request says `accept_unsourced=true`. The dashboard sends that only after a person confirms the exact lines. Critical issues can't be accepted. `Draft.confirmed_lines` keeps the lines that person confirmed.
- `POST /api/drafts/{id}/unapprove` returns an approved draft to the queue and clears `confirmed_lines`. The dashboard offers it only while no webhook or CRM is connected.
- `navigation` in `web/workspace.js` is the menu: six sections, each with its pages in order. A section opens its first page, and two or more pages a person may see become links at the top of each (`renderShell` in `web/app.js`). To add a page to a section, add its line there and its case in `render`. Grouping never changes a page's address, and the server, not the menu, decides who may read what.
- `web/lines.js` is the one place that turns a draft into labelled lines. `partsOf` splits the saved text at its checked lines and keeps the text between them, so `bodyOf` puts an unedited draft back exactly. The Studio edits those parts, and the server labels every line again on save.
- `GET /api/campaigns/{id}/report` renders `signalops/report.py`: server-side HTML with every stored or model-written value escaped, and links only for real `http(s)` sources. The agency name and logo are added in the browser by `web/report.js` and kept in its local storage. It sits under `/api/` so it is never cached and accepts `?workspace=`.
- `GET /api/export?format=sequencer` pivots approved drafts to one row per account. Contact fields come from the chosen contact, checked against the do-not-contact list again, and are otherwise empty.
- **Results:** `PUT` and `DELETE /api/drafts/{id}/outcome` (`signalops/outcome_routes.py`) keep one row per draft in `outcomes`, for the four channels that are sent, with an audit event in the same transaction. A first record needs an approved draft, in the version the page shows, and no run under way, because research empties the strongest signal until its last stage. Later changes do not, because an answer can arrive after research rewrote the draft, and they keep the first record's `version` and `signal`. The row belongs to the account (a cascading key), not to the draft. `GET /api/accounts/{id}/outcomes` reads them for the Studio. `GET /api/results` counts them in `Store.results`, which leaves simulated campaigns out when a live one is in view. `web/results.js` shows a share only from 20 sent messages.
- **The tour** (`web/tour.js`) is a bar after `#main`, fed by the sample drafts in `/api/review`. The query (`?tour=3`) holds the step and the hash holds the page, so the tour keeps no state of its own. `render` calls `draw`, which outlines the step's part of the page again after each redraw. `arrive` in `web/app.js` draws an address for `hashchange` and for the tour, since two steps share `#review`. The bar's height is the CSS variable `--tour`, and what sticks to the foot of a page sits above it.
- **Schema versions:** `store.MIGRATIONS` are numbered steps, each in one transaction, and `PRAGMA user_version` says how far a database got. A release opens a newer database only when that database says it may (`schema.oldest_reader`).
- **Off-site copies:** `signalops/offsite.py` sends a compressed, encrypted copy to S3-style storage once a day and keeps 30 days. See `docs/backups.md`.
- **Watching itself:** `/api/health` says the process runs. `/api/ready` also tries the database, the disk and the scheduler. `signalops/alerts.py` tells the operator about a late backup, nearly used up daily runs or money, failing email, three failed calls in a row to the search or AI provider, and a full disk. With an AI model set up, discovery never guesses companies when the model fails: the stage fails and says why. `.github/workflows/uptime.yml` asks from outside.
- **Releases:** `tools/release.py` deploys staging, then promotes that same image to live after a checked backup.
- `signalops/backup.py` uses SQLite's online backup through `Store.backup`, runs an integrity check, and only then prunes older copies.

## Contacts

`signalops/contacts.py` is the Hunter client, and `contact_routes.py` holds the routes. Only a person's request reaches Hunter's Domain Search; no run does.

- **Spending:** one search at a time for an account, a confirmation to repeat one within 30 days, 50 a day for a workspace and 8 at once on the server.
- **Tables:** `contacts` cascades from its account. `do_not_contact` belongs to the workspace and holds addresses and domains, subdomains included. It is checked when results are saved and at export.
- **Personal data:** phone numbers are dropped before storage, no address is built from a pattern, and the audit log names the account, never the person. Addresses are sent in request bodies, so they stay out of access logs.
- **Discover:** when a live campaign has filters and no list, `LiveResearch.discover` fills the places that news search left with companies from Hunter Discover.

## HubSpot sync

`signalops/crm.py` sends an approved live draft to HubSpot as a note on the company that matches the account's domain, creating the company when none matches. The note body is escaped HTML with the draft, score, signal, line coverage and https source links. A `crm_syncs` table keyed by draft and version makes each send idempotent. Sync runs after the approval response, records its last status for Settings, and never blocks approval. Demo accounts and unapproved drafts are refused before any request, and public mode has no CRM client at all.

### Per-workspace integrations

`signalops/integrations.py` resolves the webhook, HubSpot client and Hunter client for a workspace.

- **Storage:** a workspace's own values live in `workspace_integrations`, sealed with Fernet under `SIGNALOPS_SECRET_KEY`. The row cascades when the workspace is deleted.
- **Which values apply:** the default workspace falls back field by field to the environment variables. Client workspaces never do.
- **Clients:** they are cached per saved value, so the last delivery status survives between requests and a change applies at once.
- **What the API returns:** hosts, flags, sources and statuses, never a token. Without a key, nothing can be saved (503).
- **Monitoring:** alerts go to the webhook of the campaign's workspace.

## Monitoring

`signalops/monitor.py` keeps a memory on each account: every evidence id each signal has cited (`signal_history`) and when the first check happened (`baseline_at`). The Buying Signal Detection stage calls `diff`, which returns alerts for new signal types and new sources and updates that memory. Alerts are written in the same transaction as the account, with ids derived from the run, account, signal and kind, so a retried stage cannot duplicate them. A `watches` table holds each watched campaign's interval and next check. The server ticks every minute, queues due watches through the normal `enqueue` path, and runs them in worker threads. A watch whose campaign is already running moves to its next interval. A full site waits for the next tick. Both tables cascade when a campaign is deleted, so public-mode cleanup covers them. After a run, alerts go to the operator's webhook as one `signals.new` event.

### Email updates and data retention

With accounts on, the same loop starts `upkeep` after each tick, in a thread of its own and never two at once, so a slow mail server delays neither checks nor runs.

- **`signalops/updates.py`** sends one email after a person's first run in a workspace (`first_runs`) and a weekly digest to people who turned it on (`digests`, where a row means on). Each email is claimed in a transaction that also reads the person's current `store.roles`, so removed members and suspended companies get nothing. It is sent after the commit, so a crash can lose an email but not repeat it. A digest the mail server refused is covered by the next one.
- **Names in emails** are normalised and passed through `mailer.safe_name`. Page text never goes into an email.
- **Unsubscribing** uses a random token for each digest, stored hashed in `unsubscribe_links`. `GET /unsubscribe` only asks, and `POST` acts. The digest carries the same address in `List-Unsubscribe` for one-click buttons in mail apps.
- **`signalops/retention.py`** deletes campaigns that have been unused for `workspaces.keep_days`. `workspaces.retention_at` holds the next daily pass and starts 24 hours after the setting changes. Each campaign goes in its own transaction, which checks the setting, the last activity (`Store._last_used`) and the workspace's active runs again, and writes the counts to the audit log.

The design is in `docs/superpowers/specs/2026-12-25-email-updates-retention-design.md`.

## Live run budget

Each workspace has an optional monthly limit on live runs, counted in `live_usage`. `Workflow.enqueue` takes a run in the transaction that queues it, so runs by people, API keys and the monitoring schedule share one check, and two at once cannot both take the last. Imports and profile building take one through `paid_action` and return it if they fail. A scheduled check over the limit moves to its next interval and records `skipped_at`.

## Generated seller profiles

`signalops/profiles.py` turns a public website into a `SellerProfile`:

1. It fetches the home page through the same safe fetcher, with public-IP pinning, robots rules and size limits.
2. It fetches up to three same-site product, platform, solution, feature or pricing pages linked from the home page.
3. It makes one model call (`OpenAIClassifier.draft_profile`).

The result is validated in code:

- 1–4 products
- each product cites a fetched page that contains its name, and `Product.url` is that page
- categories filtered to the rule set
- 1–3 complete personas per product
- text clipped
- `discovery_queries` from fixed templates
- `discovery_topics` and `competitor_hint` reduced to plain words, because they later reach a search query and a prompt

Profiles live in the `seller_profiles` table with their workspace (and, in public mode, their creator's visitor hash). `Workflow.seller` resolves a campaign's profile from the built-in files first, then from that table. The hourly cleanup deletes profiles older than a day that no campaign uses.

## Public demo mode

`SIGNALOPS_PUBLIC=1` turns the app into a shared demo (`signalops/public.py`). Live runs, retries and imports into live campaigns can spend search and model credits. They are checked against per-visitor and site-wide daily counts in a `usage` table, and charged only after the action succeeds. Visitors are identified by a salted SHA-256 hash of their IP: behind a trusted proxy, that is the rightmost `X-Forwarded-For` entry. Each visitor works in an anonymous workspace derived from that hash, so only they can see, run or change their campaigns and what is under them. The sample is shared. An hourly background task deletes visitor campaigns older than 24 hours and old usage rows, and re-seeds the sample if it is missing. Demo reset is disabled in this mode.

## Security and production roadmap

Use environment variables or a project-local gitignored `.env` for credentials. Bind to loopback locally. A hosted deployment uses public mode and an explicit allowed-hosts list. URL validation and fetching block nonpublic destinations and redirects outside the allowed fetch path. Bounded reads and plain-text extraction limit untrusted page input. The UI treats excerpts and draft bodies as text. Local verification checks references, length and risky patterns before approval. A passing result still needs human source and tone review.

Accounts add sign-in, roles, API keys, an audit log and data retention (see above). A larger deployment would add SCIM, safe egress and destination policy, a durable queue, secret management, provider budgets and rate controls, stronger claim-level review and an accessibility evaluation by people (`tests/test_browser_accessibility.py` checks only what code can: names, labels, structure, contrast and target size). CRM integration would use approved writes with audit IDs and prevent duplicate activities. Track opt-outs and contact permissions in the system that owns outbound delivery. The prototype contains no delivery integration.
