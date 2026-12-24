# Accounts, Teams and Audit Log Implementation Plan

**Goal:** Let people sign in, share workspaces with roles, and see who did what, without changing the local tool or the public demo.

**Architecture:** `access.py` turns a request into an identity and a scope, and is the only place that decides who may do what. `accounts.py` holds configuration, tokens and the sign-in flow; `mailer.py` sends mail; `account_routes.py` holds the new routes. SQL stays in `store.py`.

**Tech Stack:** Python 3.11, FastAPI, SQLite, `smtplib`, plain browser JavaScript.

**Spec:** `docs/superpowers/specs/2026-12-24-accounts-teams-design.md`

Executed in one session by the agent that wrote it, so signatures live in the code, not here.

## Global constraints

- No new dependency. No third-party request from a visitor's browser.
- With `SIGNALOPS_ACCOUNTS` unset, every existing test passes unchanged.
- Tokens, session ids and keys are stored only as SHA-256 hashes and never logged, except the localhost console mailer.
- A record outside the caller's workspaces answers 404.

## Review focus (each has a test)

1. A route added later without a check: every `/api/` route is walked and must answer 401 when signed out, and 403 or 404 for a viewer's writes.
2. Two requests using one sign-in link at once: one session.
3. A removed member with an open session or a link already in their inbox.
4. Two owners demoting each other at once: one owner stays.
5. The daily cleanup on a server with paying customers' data.

## Tasks

- [x] 1. `access.py`: move scope code out of `main.py`; no behaviour change
- [x] 2. Config, mailer, tokens, sessions, sign-in (`tests/test_accounts.py`)
- [x] 3. Identity, memberships and roles in scope; workspace routes; cleanup and limits (`tests/test_teams.py`)
- [x] 4. Invitations, members, sessions, account deletion
- [x] 5. API keys and the MCP server
- [x] 6. Audit log and `approved_by` (`tests/test_audit.py`)
- [x] 7. Sign-in page, Team page, Audit log page, viewer mode (`tests/test_browser_accounts.py`)
- [x] 8. README, ARCHITECTURE, `.env.example`; full checks; review
