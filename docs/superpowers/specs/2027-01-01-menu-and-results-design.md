# A simpler menu, and results

Date: 2027-01-01. Two gaps from the enterprise plan: the menu has 13 items, and nothing counts replies or meetings. The
plan said to ask partners about the menu first. There are no partners yet, so the plan's own proposal is built.

## Approaches

| Part | Chosen | Turned down |
| --- | --- | --- |
| Menu | Six sections; related pages become links at the top of a section. Every page keeps its address | Merging pages into one: more to relearn, and bookmarks and emailed links would break |
| Results | A person records what happened to an approved message | Reading replies from a mailbox or a CRM: needs new access to private mail, and nobody has asked. It can fill the same table later |

## Part A: the menu

| Section (opens) | Links at the top of its pages |
| --- | --- |
| Overview (`overview`) | Overview, Results (`results`) |
| Review (`review`) | Waiting for review, Outreach Studio (`outreach`) |
| Campaigns (`campaigns`) | none |
| Accounts (`accounts`) | Accounts, Buying signals (`signals`), Monitoring (`monitoring`) |
| Agents (`agents`) | Agents, Activity (`activity`) |
| Settings (`settings`) | Settings, Your company (`company`), Team (`team`), Audit log (`audit`) |

- Order is as in the table. The operator's Companies console stays above it. `me` stays at the foot of the menu.
- Every address works as before, including `?` queries. The section is marked as current on all its pages, including one
  account, one agent and a new campaign. `aria-current="page"` is on the menu item only when its own page is open, and
  `aria-current="true"` on its other pages.
- The links are a `<nav aria-label="{section} pages">` of plain links, not ARIA tabs: each changes the address. One
  account, one agent and a new campaign or agent show no links: the breadcrumb leads back.
- Team and Audit log keep their rules on who sees them. A section with one visible page shows no links.
- Counts: drafts waiting on Review; unread changes on Accounts and on its Monitoring link.
- The breadcrumb names the section and the page: `Accounts / Buying signals`. The browser title keeps the page's name.
- Phones: the links scroll sideways inside their own row; the page itself never does. Targets are 44 px high.
- Look: Highlighter. The open link has the grey already used for the open menu item. No new colours, and no motion beyond
  what the menu has.

## Part B: results

**Recording.** On an approved email, LinkedIn message, cold call or follow-up, a person who can edit chooses one:
`sent` (Sent, no answer yet), `replied` (Replied), `meeting` (Meeting booked), `declined` (Said no). Each can be changed or cleared.
Objection handling and the AE handoff are never sent, so they have none (409). A first record on a draft that is not approved answers 409. After that the record can
still change: an answer may arrive after the approval was taken back or new research rewrote the draft.

- `PUT /api/drafts/{draft_id}/outcome` with `{"kind": ...}`, and `DELETE` of the same. Both go through the workspace scope
  (404 outside it) and the same check as editing a draft, so the shared sample refuses. Each writes one audit event
  (`draft.outcome_recorded`, `draft.outcome_cleared`) and nothing when nothing changed.
- No free text, no name, no address: what a prospect said is personal data and is not needed to count.

**Stored** in `outcomes` (database version 4, one new table): `draft_id` primary key, `account_id` referencing accounts with
cascade, `version`, `channel`, `signal`, `kind`, `recorded_at`, `actor`. `signal` is the category of the account's strongest signal
when first recorded, or empty. It is a copy because new research may replace the signals. An outcome outlives a new research
run that replaces drafts, and goes with its account, campaign, workspace and company.

**Counting.** `GET /api/results?campaign_id=` answers
`{approved, sent, replied, meetings, declined, by_signal: [...], by_channel: [...]}`, each row `{name, sent, replied, meetings, declined}`.

- `sent` counts every recorded outcome: a reply means the message was sent. `replied` counts replied, meeting and declined.
- `approved` counts approved drafts of the four channels. Rows are ordered by sent, then name. No signal is named `No dated signal`.
- Simulated accounts are left out as soon as the campaigns in view include a live one; the answer says `simulated: true` when
  everything counted is simulated, and the page then says so.
- The workspace download has every outcome.

**The page** (`#results`, `web/results.js`): one sentence that says what happened ("14 messages sent, 3 answered, 1 meeting"), a
filter by campaign, then two tables: what opened conversations (by signal) and where (by channel). Each row has counts, and a
bar only beside them. **A percentage appears only from 20 sent messages in that row**; below it the row says `Too few to compare`.
The page says that people record these by hand, and that they do not show the signal caused the reply.
Empty: what to do next, with a link to approved messages or to review.

## Left out

Reading mail, CRM stages, notes on a reply, changing the score from results, and a chart over time.

## Tests

A: each address opens its page with the right section marked; six items for a local install; team and audit rules; no sideways scroll at
390 px; accessibility check on every page. B: every kind, the refusals, isolation, viewer, sample, rerun keeps, deletion removes,
migration from version 3, counting rules (20 exactly, mixed simulated and live), download; browser: record, see, clear.
