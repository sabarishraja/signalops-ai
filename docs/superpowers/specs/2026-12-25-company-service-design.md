# SignalOps as a service: companies, setup and the operator's console

Date: 2026-12-25. Status: requested by the owner ("I want to sell this to enterprises"); details decided while building.

## Goal

A company finds SignalOps, registers, describes its product, names who to research, and the agents start. The owner of
SignalOps sees every company that registered and can act on it. No demo stands in the way.

## Who is who

| Level | Who | Can |
| --- | --- | --- |
| Operator | The owner of SignalOps (`SIGNALOPS_OWNER_EMAIL`) | See every company, set its monthly runs, suspend it |
| Company | A customer. Has one or more workspaces | Its work is invisible to every other company |
| Workspace | One client, team or product line of a company | Campaigns, profiles, drafts, audit log |
| Person | Owner, member or viewer of a workspace | As in `2026-12-24-accounts-teams-design.md` |

    Visitor -> Register -> emailed link -> Company + first workspace + owner
                                               |
                               1. Your product (seller profile)
                               2. Who to research (domains, links or a CSV; weekly checks)
                               3. Agents start -> review queue
                                               |
    Operator <- email about the registration <- Companies console: use, people, status

## Decisions

- **One switch.** `SIGNALOPS_SIGNUPS=company` turns this on, with `SIGNALOPS_ACCOUNTS=1`. It refuses to start with
  `SIGNALOPS_PUBLIC=1`: a paid service and an anonymous demo do not share a server. Every other mode is unchanged.
- **Registration** takes company, website, name and work email. The company exists only after the emailed link is used,
  so nobody can register with someone else's address. The answer never says whether an address is known. A person who
  already registered a company is signed in to it instead of getting a second one.
- **Active at once, with a limit.** A new company starts with `SIGNALOPS_COMPANY_RUNS` live runs a month (25). A manual
  approval step would stop buyers at the door; the limit and Suspend contain the risk instead. The company's count is
  kept apart from its workspaces, so deleting a workspace does not give runs back.
- **Setup needs no AI key.** The product form is five short answers, and the remaining profile fields get plain
  defaults that can be edited later. With a model configured, SignalOps can draft it from the website instead. Each step
  saves through the normal routes, and the page works out where you are from what exists, so leaving half way is safe.
- **No sample data for customers.** Company workspaces see only their own seller profiles and run only live research.
- **The operator sees the account, not the work.** Company, people, status, counts, limits and last activity. Never
  drafts, sources, researched companies, feedback or tokens. That is what enterprise buyers ask about, and the privacy page says it.
- **Suspending** locks everyone in the company out on their next request, API keys and scheduled checks included.
  Nothing is deleted, and reactivating restores it.
- **Operator actions are visible to the customer** in its own audit log, as "SignalOps".
- **Runs wait their turn.** With many customers, "another campaign is running" is the wrong answer. Runs queue, and
  each finishing run starts the next. A company has at most 3 runs waiting or running, so one cannot block the rest.
- **Webhooks are checked again at delivery.** Strangers can now save one, and an address can change after it is saved.

## Architecture

    web/register + signin.js   web/setup.js          web/operator.js
            |                      |                       |
    account_routes.register   /api/sellers (new)     operator_routes (/api/operator/*)
            |                 /api/campaigns, watch,        |  gate(): operator only
    accounts.Accounts          run (existing)               |
            +----------------------+-----------------------+
                          accounts.py    registration rules; profiles.py builds the product profile
                          store.py       companies, registrations, company_usage; workspaces.company_id
                          workflow.py    queue: claim -> run -> start next

`store.roles` leaves out the workspaces of a suspended company, so every existing route refuses without a change.

## Limits of this design

- One server and one SQLite file. That fits tens of companies, not thousands. Postgres and separate workers come after that.
- No billing, plans, terms or company-wide roles yet. Single sign-on is in `2026-12-25-sso-design.md`. The operator sets limits by hand.
- A run in progress when the server restarts is marked failed and can be retried. Queued runs stay queued and start again
  (`2026-12-25-service-guard-design.md`).

## Rejected

- A database or server for each company: safer isolation, but too much to run before the first customer.
- "Log in as the customer" for the operator: useful for support, and a promise broken on the first sales call.
