# Accounts, teams and an audit log (Phase 3, step 3)

Date: 2026-12-24. Status: decided while the owner was away ("think for yourself"). It settles the ⚑ decisions in `2026-12-20-phase3-workspaces-design.md` for now. Each can be changed later.

## Why

The hosted site is a demo: a visitor is a hashed IP address and their work is deleted after a day. A real customer has to sign in, keep their work, bring in teammates and clients, and be able to say who approved what. The first customer is a small agency, so one person must belong to several client workspaces, and a client must be able to look without changing anything.

## Decisions

| Question | Decision | Why, and what was rejected |
| --- | --- | --- |
| First customer | Small go-to-market agencies | Client workspaces and reports exist already. Clay grew the same way. |
| Sign-in | Emailed link, single use, 15 minutes | No passwords to store. Google later. Hosted auth adds a vendor and sends visitors to a third party. |
| Email | Plain SMTP from the standard library | Works with Resend, Postmark, SES or a company mail server. No vendor SDK. |
| Database | SQLite | One machine, one writer. All SQL stays in `store.py`. |
| Default | **Off.** `SIGNALOPS_ACCOUNTS=1` turns it on | The local install and the public demo behave exactly as before. |
| Who may join | `SIGNALOPS_SIGNUPS=invite` (default) or `open` | Nobody unexpected can spend the owner's search and model credits. |

## Modes

| `ACCOUNTS` | `PUBLIC` | Behaviour |
| --- | --- | --- |
| off | off | Local tool, no sign-in (unchanged) |
| off | on | Anonymous demo (unchanged) |
| on | off | Private team server. Every `/api/` route needs a session or an API key |
| on | on | The demo for anonymous visitors. People who sign in get lasting workspaces |

Startup refuses to continue when accounts are on and: `SIGNALOPS_BASE_URL` is missing; it is not https (localhost excepted); there is no mail server (localhost may print links to the log with `SIGNALOPS_EMAIL_CONSOLE=1`); or sign-ups are by invitation and `SIGNALOPS_OWNER_EMAIL` is missing.

## Sign-in

1. `POST /api/auth/request {email}` always answers 202 with the same body, whether or not the address may sign in. Mail goes out after the response. Limits: 5 an hour per address, 30 an hour per IP address; both answer 429.
2. The mail links to `<base url>/signin#token=…`. The token is in the fragment, so it reaches no server log or Referer. The page asks for a click before using it, because mail scanners open links.
3. `POST /api/auth/verify {token}` uses the token once, creates the person, accepts invitations for that address, and sets the session cookie: random, HttpOnly, SameSite=Lax, Secure on https, 30 days.
4. Only SHA-256 hashes of sign-in tokens, session ids and API keys are stored.
5. An address may sign in when it already belongs to a workspace, has an open invitation, is the owner's address, or sign-ups are open. This is checked at both steps, so removing someone also stops a link already sent. Removing someone from their last workspace on an invite-only server ends their access.
6. The owner's address owns the default workspace on a private server. With open sign-ups, or for the owner on the public server, a first sign-in creates a workspace.

## Roles

| | Viewer (a client) | Member | Owner |
| --- | --- | --- | --- |
| Read campaigns, accounts, drafts, reports; export | yes | yes | yes |
| Create, run, edit, approve, watch | no | yes | yes |
| Leave feedback on a draft (added the same day, `2026-12-24-draft-feedback-design.md`) | yes | yes | yes |
| Create another workspace | no | yes | yes |
| Rename, delete, integrations, members, API keys, audit log, full data download | no | no | yes |

- Enforced on the server in one place: a viewer's write is refused when the scope is resolved. Hidden buttons are only a convenience.
- A workspace always has an owner. The last one cannot leave, be removed or be demoted.
- A workspace the caller does not belong to answers 404.

## Invitations

- An owner invites an address with a role. It lasts 7 days, can be revoked, and re-inviting replaces it.
- The invitation mail carries a sign-in link that lasts as long.
- At most 50 members and open invitations a workspace, and 50 invitation mails a day a workspace.

## API keys

- `Authorization: Bearer so_…` for scripts, n8n and the MCP server (`SIGNALOPS_API_KEY`).
- A key belongs to one workspace and is a viewer or a member, never an owner. It is shown once.
- Removing or demoting an owner revokes the keys they made.

## Audit log

- `audit_events`: workspace, time, actor, action, target, a short summary. Append only: there is no route to change it.
- Recorded: workspace created and renamed; members invited, joined, changed, removed; keys made and revoked; integrations changed (which field, never the value); campaigns created, run, watched; drafts edited, rewritten, approved (with the number of lines confirmed without a source), undone, sent to HubSpot; exports.
- An approval and its audit event are written in one transaction.
- Names are looked up when the log is read, so a deleted account shows as "Former member".
- Local installs record events too, as "Local user". Anonymous demo visitors are not recorded.
- Drafts gain `approved_by`.

## Limits and data

- On the public server a customer gets `SIGNALOPS_ACCOUNT_DAILY_RUNS` live runs a day (default 10), shared by every workspace they own, so creating workspaces buys nothing. They also count towards the site's daily limit, which stays the ceiling on spending.
- The 24-hour cleanup deletes only workspaces with no members.
- Integrations and live watches stay off on the public server, as the project rules say.
- A person can see and end their sessions, download a workspace they own as JSON, and delete their account. Workspaces they alone belong to go with it.

## Also fixed

`GET /api/demo/evidence/{id}` searched every workspace. It is scoped now, like every other read.

## Not in scope

Google sign-in, SSO, SCIM, billing, Postgres, client approvals.
