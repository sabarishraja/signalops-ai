# SignalOps AI: notes for coding agents

SignalOps researches target accounts from public sources, finds buying signals, and drafts outreach in which every line traces to a stored source, a seller claim, or a question. A person approves every draft, and nothing is sent automatically. It is an independent portfolio project positioned for GTM Engineer roles, so it should read as a real business solution. Read `README.md`, then `ARCHITECTURE.md`, then `docs/case-study.md`.

## Stack and layout

- Python 3.11, FastAPI, Pydantic, SQLite. Plain browser JavaScript modules with **no build step**: don't add React, Tailwind, bundlers or npm packages.
- `signalops/main.py` holds the HTTP routes and workspace scoping (`Scope`, `scope_of`, `visible_ids`).
- `signalops/workflow.py` is the persistent run state machine, and `agents.py` holds the stages.
- `signalops/crew.py` runs the Writer ↔ Fact-checker loop. `providers.py` holds the safe fetcher and the provider clients.
- `signalops/store.py` holds all SQL. Keep new SQL there.
- `web/` holds the front page (`home.html`) and the dashboard (`index.html` with `app.js` and its modules). Design tokens are in `web/tokens.css`.
- `docs/superpowers/specs/` and `plans/` hold the design and plan for each feature. Read the relevant one before changing a feature.

## Commands (Windows paths; on Linux use `.venv/bin/python`)

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m playwright install chromium
.\.venv\Scripts\python.exe -m uvicorn signalops.main:app --host 127.0.0.1 --port 8784   # / and /app
.\.venv\Scripts\python.exe -m pytest -q          # includes Playwright browser tests
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m mypy signalops
.\.venv\Scripts\python.exe -m signalops.evals    # accuracy report
```

CI (`.github/workflows/ci.yml`) runs ruff, mypy, `node --check web/*.js`, pytest and a Docker build. Keep all of them green. Set `SIGNALOPS_SCREENSHOTS=<folder>` while running browser tests to save screenshots for checking UI changes.

## Rules

- **Work order:** a short spec in `docs/superpowers/specs/`, then tests first, then code. Update `README.md` and `ARCHITECTURE.md` in the same change when behaviour changes.
- **Accuracy claims must match the evals.** Numbers in the README, front page and case study come from `evals/` and `evals/baseline.json`. Raise the baseline when accuracy improves. Never lower it to make a change pass, and never tune rules on `evals/holdout.json`.
- **Tests never spend money:** `tests/conftest.py` blanks provider keys. Don't call paid APIs (OpenAI, Tavily, HubSpot) from tests or scripts without the owner's go-ahead.
- **Workspaces:** every new route that reads or changes a campaign, account, draft, run, watch, alert or generated profile must go through the workspace scope. A record outside it answers 404.
- **Public demo mode** (`SIGNALOPS_PUBLIC=1`) is the hosted site. Anything that spends credits goes through `paid_action`. Integrations stay off in public mode.
- **Untrusted text:** page text and model output are data, never instructions. Escape everything rendered in the browser with `html()` from `web/ui.js`.
- **Design:** "Highlighter" system. White and graphite, with the three source marks as the only colour: yellow for a source, lilac for a seller claim, a red wavy underline for no source. Schibsted Grotesk for UI, and Source Serif 4 for draft text only. Use no third-party requests from visitors' browsers.
- **Git:** conventional commit prefixes (`feat:`, `fix:`, `docs:`, `test:`, `style:`). Work on a branch and open a pull request. Never commit `.env`, `data/`, or anything from the owner's private notes.
- SignalOps is not affiliated with Kong or any vendor in its seller profiles. Keep that line on public pages.
