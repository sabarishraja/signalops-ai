# Phase 3: workspaces, accounts and Postgres. Design and decisions

Date: 2026-12-20. Status: **proposal, waiting on the owner's decisions** (marked ⚑). Update 2026-12-21: step 2 is built without users or memberships, and none of the ⚑ decisions were needed. See `2026-12-21-workspaces-design.md`.

## Why

SignalOps is single-tenant today. Locally, everything belongs to whoever runs it. In public mode, a visitor is a salted hash of an IP address, and their data lives for 24 hours. That works for a demo, but not for the first customers named in the positioning: founders who still do the selling, and small GTM agencies. They need to:

- sign in from any device and keep their campaigns, watches and approvals;
- share one workspace with a teammate or a client, which agencies need;
- have scheduled monitoring run for weeks without being cleaned up;
- keep their HubSpot token and webhook per workspace, not per server.

## Current state (measured)

- 23 SQLite-specific code paths: `json_extract`, `BEGIN IMMEDIATE`, `INSERT OR IGNORE`, `PRAGMA`, `rowid` ordering and `executescript`, in `store.py`, `workflow.py`, `public.py`, `main.py` and `providers.py`.
- Ownership is one nullable `owner` column on campaigns and seller profiles, checked in 22 places in `main.py` through `require_owner` and `visitor_hash`.
- The webhook and HubSpot client are server-wide singletons built from environment variables.

## Proposal

### 1. Workspaces first, on SQLite

Add `users`, `workspaces` and `memberships(user_id, workspace_id, role)`. Every campaign, seller profile, watch and alert gets a `workspace_id`. `require_owner` becomes `require_member(request, workspace_id, role)`. The local single-user install gets one implicit workspace and no login, so `python -m uvicorn …` keeps working with zero setup. This is the bulk of the work, and it doesn't depend on the database.

### 2. Sign-in ⚑

| Option | Cost | Work | Notes |
| --- | --- | --- | --- |
| **Email magic link** (recommended) | An email API (Resend or Postmark free tier) | Small: a signed, expiring token by email, then a session cookie | No passwords to store. Fits the "founder tries it" flow. Needs a sending domain (DNS at Namecheap). |
| Google OAuth | Free | Medium: OAuth client, consent screen, verification for public use | Most B2B users have Google. Verification takes time. |
| Hosted auth (Clerk, Auth0) | Free tiers, then per user | Small code, a new vendor | Fastest. Adds a dependency and a vendor's UI. |

The recommendation is a magic link with HttpOnly, SameSite=Lax session cookies. The cookie is signed with a server secret and stored as a session row, so it can be revoked. CSRF needs no new defense, because the app already rejects cross-origin writes in `browser_boundary`.

### 3. Postgres ⚑

| Option | Cost | Notes |
| --- | --- | --- |
| **Stay on SQLite on the Fly volume** (recommended until there are paying users) | $0 extra | One machine, one writer. WAL handles the current load. Back up continuously with Litestream to S3-compatible storage, which costs little at this size. |
| Fly Managed Postgres | A fixed monthly fee per cluster (check current Fly pricing) | Real HA and backups. |
| Neon or Supabase free tier | $0 to start | Serverless Postgres. Cold starts add latency to the first request. |

Recommendation: build workspaces on SQLite now, and put SQL behind the `Store` class, where almost all of it already is. Move the 23 dialect-specific statements into small methods. Then a Postgres `Store` becomes a contained change made when the first team signs up, not a rewrite. The JSON payload columns map to `jsonb`, and `json_extract(payload, '$.x')` maps to `payload->>'x'`.

### 4. Per-workspace integrations

The HubSpot token and webhook URL move from environment variables to a `workspace_secrets` table, encrypted with a server key (`SIGNALOPS_SECRET_KEY`, Fernet). The environment variables remain the local install's defaults. Public mode keeps integrations off, as it does today.

### 5. Data lifetime

Signed-in workspaces are exempt from the 24-hour cleanup. Anonymous visitors keep today's behavior, so the public demo stays free to run. Deleting a workspace deletes its rows through the cascades that already exist.

## Order of work

1. Store refactor: move dialect-specific SQL behind named methods. This changes no behavior and is covered by the current tests. **Done 2026-12-21: every SQL statement now lives in `store.py`. `json_extract` (13 uses), `BEGIN IMMEDIATE`, `INSERT OR IGNORE`, `rowid` ordering and `PRAGMA` remain there, in one file, for a Postgres `Store` to replace.**
2. Workspaces and memberships on SQLite, with the local install's implicit workspace. **Workspaces done 2026-12-21; memberships come with sign-in.**
3. Sign-in (the chosen option), sessions, and roles: owner, member.
4. Per-workspace secrets and integrations.
5. Postgres `Store`, when needed.

## Decisions needed from the owner

1. ⚑ **Sign-in:** a magic link (needs an email API account and a sending domain), Google, or hosted auth?
2. ⚑ **Database:** stay on SQLite with Litestream backups for now (recommended), or pay for Postgres now?
3. ⚑ **Public demo:** should signed-in users get more live runs a day than anonymous visitors? If yes, how many?
