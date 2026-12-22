# Client workspaces (Phase 3, step 2, without sign-in)

Date: 2026-12-21. Status: decided by the supervisor while the owner was away. The owner asked for building to continue without check-ins. It builds step 2 of `2026-12-20-phase3-workspaces-design.md` and leaves the three ⚑ decisions (sign-in, database, signed-in limits) open.

## Why

- **Agencies need one workspace per client.** In the market research, agencies are one of the two first segments, and per-client workspaces are their first requirement. Today a local install keeps every client's campaigns, seller profiles, watches and approvals in one list.
- **The public demo leaks reads.** Public mode checks ownership on changes only. `GET /api/campaigns`, `/api/accounts`, `/api/accounts/{id}`, `/api/runs`, `/api/metrics` and `/api/export` return every visitor's campaigns, drafts and target companies to anyone. A visitor's target list is exactly what they would not want shared.
- **Sign-in and memberships need a container to attach to.** Building the container first, on SQLite, leaves sign-in as a contained change later.

## Decisions

1. **A workspace owns campaigns and generated seller profiles.** Accounts, drafts, runs, watches, alerts and CRM syncs belong to a campaign, so they follow it. Built-in seller profiles are shared by every workspace.
2. **Local install:**
   - One workspace, `default` ("My workspace"), always exists. It can be renamed but not deleted.
   - More can be created, renamed and deleted, up to 50.
   - No login. Whoever runs the server can open every workspace, as today.
   - The sample campaign lives in `default`.
3. **Public mode:**
   - Each visitor has one anonymous workspace, `visitor-` followed by the first 24 hex characters of their salted hash. It is virtual: there is no row, and nothing to clean up beyond today's 24-hour cleanup.
   - Visitors cannot create, rename, delete or switch workspaces, so the API answers 403.
   - The shared sample stays visible to everyone, as now.
4. **Selecting a workspace:**
   - In order: the `X-SignalOps-Workspace` header, then `?workspace=`, then the `signalops_workspace` cookie.
   - The dashboard sends the header with every request and adds `?workspace=` to download links. API clients and the MCP server use the header.
   - The cookie only remembers the last choice, so a new tab opens there. Each tab keeps its own workspace, so switching in one tab never moves another. A code review found that a cookie alone did exactly that.
   - With none of the three, it is `default`. An unknown id returns 404.
   - Public mode ignores all three and always uses the visitor's workspace. Visitors cannot add companies to the shared sample (403); editing and approving its drafts stays open so they can try the flow.
5. **Every read is scoped.** A record outside the current workspace answers 404, exactly as if it did not exist. List endpoints return only the workspace's records.
6. **Deleting a workspace:**
   - deletes its campaigns, whose cascades remove accounts, drafts, runs, steps, watches, alerts and CRM sync records
   - deletes its generated profiles
   - is refused (409) while one of its campaigns has a queued or running run
7. **Exports** are named `signalops-<workspace>-outreach.<format>`, so files for different clients don't collide.
8. **Storage:**
   - `workspaces(id, name, created_at)`
   - a `workspace_id` column on `campaigns` and `seller_profiles`, indexed
   - Existing databases are migrated in place. Rows without an owner go to `default`, and rows with an owner go to that visitor's workspace.
   - `Campaign.workspace_id` is also kept in the payload.
9. **Not in scope:** users, memberships, roles, sign-in, per-workspace integration secrets, and Postgres. Monitoring stays one server-wide loop, and alert events carry the workspace name.

## UI

- The breadcrumb's "Workspace" label becomes a workspace menu, shown locally only. It lists workspaces with their campaign counts, switches between them, and offers "New workspace".
- Switching sets the cookie, clears page state, and reloads data.
- Settings gains a Workspace panel: rename, and delete with a confirmation that names what will be removed.
- In public mode the label reads "Your demo workspace" and has no menu.

## Tests

- **API:** scoping of every read, 404 across workspaces, create, rename and delete with their limits and conflicts, cookie and header selection, the migration of an old database, export file names.
- **Public:**
  - two visitors cannot see each other's campaigns, accounts, runs, metrics or exports
  - both see the sample
  - workspace management answers 403
- **Browser:** create a client workspace, see it empty, create a campaign there, switch back and see the sample but not the new campaign.

## Per-workspace integrations (Phase 3, step 4)

Added the same day, after workspaces.

- **What each workspace stores:**
  - its own webhook URL, webhook signing secret and HubSpot private-app token
  - kept in `workspace_integrations`, one row per workspace, which cascades with the workspace
  - encrypted with Fernet under `SIGNALOPS_SECRET_KEY`
- **Without a key,** nothing is stored. The API answers 503 and Settings explains how to create one. A database copied or backed up without the key reveals no tokens.
- **Which settings apply:**
  - The default workspace uses its saved value for each field, and falls back to the environment (`SIGNALOPS_WEBHOOK_URL`, `SIGNALOPS_WEBHOOK_SECRET`, `HUBSPOT_TOKEN`), as before.
  - **Other workspaces never fall back to the environment.** An agency's client B must not post into the agency's Slack or write notes into its HubSpot by accident.
- **The API never returns a secret.** It returns whether each one is set, the webhook's host, whether it is signed, where the value came from (`workspace` or `environment`), and the last delivery status.
- **Updating:** a field that is omitted is kept, and an empty string clears it. Webhook URLs must use https.
- **Public mode** keeps every integration off, and the endpoints answer 403.
- **Monitoring alerts** go to the webhook of the campaign's workspace.
- **After the second code review:**
  - **A rotated or wrong key:** the workspace reads as unconfigured and Settings asks for the values again, where before every request failed. A new save replaces the unreadable row.
  - **Saves are serialized.**
  - **Webhooks saved in the app must resolve to public addresses,** unless `SIGNALOPS_ALLOW_PRIVATE_WEBHOOKS=1`.
  - **Validation errors no longer echo the rejected value.**
  - **HubSpot company ids are reused only for the same token,** identified by a fingerprint stored on each sync.
  - **The client cache holds one entry per workspace.**
  - **Known limit:** the default workspace can't switch off an environment value; unset the variable instead.
