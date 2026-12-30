# SignalOps product plan

Date: 2026-12-25. Written at the owner's request, while they were away, so that features follow a plan instead of piling
up. The owner has not reviewed it. Choices made for them are marked **(call)** and can be reversed.

## 1. What the product is

A company tells SignalOps what it sells. A team of agents finds companies that may need it, reads what those companies say
in public, works out whether there is a reason to write now, finds who to write to, and drafts the message. A person
decides. Every line, signal and contact shows where it came from.

The promise that sets it apart is that last sentence. Each part of this plan has to keep it: an agent that cannot show
its grounds does not ship.

**Not goals:** sending email, scraping LinkedIn, being a contact database, or an open-ended agent that chooses its own
tools. Pricing is left for later, as the owner asked.

## 2. The owner's questions

| Question | Today | Decision |
| --- | --- | --- |
| Agents for research campaigns | Eight fixed stages, two of them a Writer and Fact-checker loop | Keep the fixed workflow as orchestrator. Add **scouts**: agents a company makes, that run in its campaigns |
| On what grounds is something a buying signal? | Fifteen rules in code, plus a model vote. The app shows the result, not the reasoning | Show the exact sentence, who found it, its points, and the sentences that were considered and turned down |
| Which sources do agents look into? | Company pages, newsroom links and news search. Not shown when a page is refused | A source list for every account with the outcome of each visit, and a page that says what is read and what never is |
| LinkedIn? | Not read | Still not read. Its help pages prohibit bots and other unauthorised automated access. SignalOps shows a people-search link that a person opens |
| How are targets found? | News search and a model, or a pasted list | Add Hunter Discover, which finds companies by industry, place and size, and is documented as free |
| How are contacts found? | Not at all | Hunter Domain Search with the customer's own key, for the roles the Persona agent suggested, when a person asks |
| Agents a company can create, see and judge | Agent Activity lists steps | An **Agents** page: who they are, what they may do, how they perform, and a form to create one |
| Several agents for building SignalOps itself | Roles described in private notes | Role files in `.claude/agents/` and a written handoff order (section 6) |

## 3. Architecture

```
          ┌──────────────── Workflow: the only orchestrator ─────────────────┐
targets → │ Discovery → Research → Scouts* → Signals → Products → Roles      │ → person decides
          │                → Writer ⇄ Fact-checker → Quality → Priority      │      │
          └───────┬──────────────┬───────────────────────────────┬───────────┘      ├→ Contacts (on request)
                  │              │                               │                  └→ export, webhook, HubSpot
            source readers   evidence store                 step records → Agents page
      (company, news, jobs)  (quote, URL, date)       (time, calls, results, people's verdicts)
* made by the company, zero to five for each campaign
```

Rules that hold for every agent, built in or not:

1. **The workflow decides what runs next.** Agents never call each other or pick tools. This keeps cost bounded, runs
   resumable and results explainable.
2. **An agent reads evidence and returns typed results.** Anything it claims carries a quote that code checks against
   the stored text.
3. **A fixed budget.** Model calls and searches for each account are capped, and counted on the step.
4. **A model failure is not a run failure.** The rule-based version takes the turn, and the record says so.
5. **People are the measure.** Approvals, edits and right/wrong marks are what an agent's performance page reports.

## 4. Infrastructure

| Concern | Now | Move when | Move to |
| --- | --- | --- | --- |
| Database | SQLite (WAL) on one Fly volume, all SQL in `store.py` | A second machine is needed, or write waits show up | Postgres. `store.py` is the only file with SQL |
| Runs | Threads in the web process, queue in the `runs` table | Runs slow the pages down, or deploys interrupt too many runs | The same queue, read by a separate worker process with a lease on each run |
| Secrets | Fernet with one key | A customer asks for rotation or their own key | A key for each company, wrapped by a managed key service |
| Cost control | Limits by day, month and server | Pricing is decided | The counts kept on each step from this build, priced |
| Observability | Step records and logs | The service has customers | Error reporting and an uptime check; the going-live guide lists both |
| Model | Any OpenAI-compatible endpoint | An agent's evals show it needs another model | A model setting for each agent, chosen from evals |

**(call)** Nothing moves early. One machine and SQLite carry a first group of customers, and each move above is contained.

## 5. Order of work

- **A. Agents you can see and make** (this build): grounds, source visits, job boards, scouts, Agents page, verdicts,
  contacts, Hunter Discover, project agents.
- **B. Go live as a service:** the owner's steps in `docs/going-live.md`. Nothing in A blocks it.
- **C. Agents that check style:** reviewer agents with a company's own writing rules, run beside the Fact-checker.
  (The rules code can check were built on 2026-12-29: `2026-12-29-writing-rules-design.md`.)
  Then a small eval set for each scout, built from its right/wrong marks. (Built on 2026-12-29 for phrases:
  `2026-12-29-agent-checks-design.md`.)
- **D. More sources:** SEC filings for listed US companies (needs a contact address in each request, so the owner has to
  choose one), changelogs, and status pages. One reader at a time, each with evals.
- **E. Outcomes:** replies and meetings from the CRM, so performance means results and not only approvals. Salesforce.
- **F. Scale:** the worker process, then Postgres.

## 6. How SignalOps itself is built by agents

Role files live in `.claude/agents/`. The main session is the supervisor, and the only one that merges.

1. **architect** writes or checks the spec: scope, contracts, limits.
2. The supervisor commits shared models and schema first, so builders do not collide.
3. **builder** agents work in parallel, each in its own worktree, on parts that share no files. Tests first.
4. **qa** runs everything, and tries to break the feature in a real browser.
5. **reviewer** reads the diff with fresh eyes for isolation, cost, untrusted text and false claims.
6. The supervisor fixes or hands back, runs every check, and opens the pull request.

## 7. Risks

- **Contacts are personal data.** The customer is responsible for a lawful basis. SignalOps keeps the source and date of
  each address, a do-not-contact list, and deletes contacts with their account. It is off in the public demo.
- **Hunter's terms** (section 8) forbid building "a similar or competitive service" without consent. SignalOps uses each
  customer's own account and never pools or resells results. The owner should ask Hunter before selling this widely.
- **Scouts can be badly made.** The try-out shows matches on stored pages before saving, and the performance page shows
  how often people marked an agent wrong.
