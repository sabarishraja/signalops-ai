# Case study: outreach where every line traces to a source

[Live demo](https://signalops.sabarishraja.com) · [Code](https://github.com/sabarishraja/signalops-ai)

## The problem

AI sales tools write fluent outreach fast, and a lot of it is invented. A rep who sends "Congrats on your Kubernetes migration!" to a company that never did one loses the deal and the domain's reputation. Founders who still do the selling, and small agencies who research accounts for clients, need speed without that risk. They need to see why each line is there.

## What I built

SignalOps researches target accounts from public sources and finds buying signals. It maps them to a seller's products and drafts outreach for six channels. The rule that shapes everything: **a line in a draft must trace to a stored source, a stated seller hypothesis, or be a question.** Anything else is flagged.

| Stage | What it produces |
| --- | --- |
| Discovery | Candidate companies from filters, a list of names, or URLs. Publishers, big tech and the seller's own competitors are excluded. |
| Research | Dated source records with excerpts and retrieval times |
| Signals | Fifteen signal types, ten technical and five about timing. Rules match explicit statements; an optional model vote must quote the source verbatim. |
| Product and persona | Seller-profile products with a problem hypothesis, a discovery question, a disqualifier and buyer roles |
| **Agent crew** | A Writer agent drafts. An independent Fact-checker attributes every line. Flagged lines go back for one revision. |
| Prioritization | A six-part score with its reasons shown |
| Human review | Edit, approve, export, or post to Slack or n8n through a signed webhook |

A seller can also start from their own website. **Your company** reads the home page and up to three product pages, and one model call drafts a seller profile. Each product is shown with the page it was found on, so the same rule applies to the profile.

## Design decisions

- **Bounded orchestration, not an autonomous agent.** The workflow is a persistent state machine with retries, recovery and cancellation. The two-agent loop runs inside one stage, with a hard budget of four model calls per account, and every agent turn is stored and shown. I rejected a free-running supervisor model, because unpredictable cost and order would undercut the traceability the product sells.
- **The model can only take support away.** The model fact-checker can mark a line unsupported but can never mark one supported. The rules decide first.
- **Seller profiles are data.** The first version was built for one vendor. Moving products, personas, exclusions and search templates into JSON profiles made it work for any B2B seller without code changes. A fictional second profile proves it.
- **A public demo that can't run up a bill.** Live runs are limited per visitor and site-wide each day.
  - A run is reserved atomically before it starts and refunded if it fails, so parallel requests can't slip past the limit.
  - Visitors are identified by a salted hash, never a stored IP.
  - Each visitor works in a private workspace, and a concurrency cap and a daily cleanup complete it.
  - The test suite blanks provider keys, so tests can never spend real credits.
- **Generated profiles are checked in code, not trusted.** A generated product must be named on the page it cites, or it is dropped. Only the fifteen known signal types are kept. Search queries come from fixed templates, and model-written phrases that reach later prompts or searches are reduced to plain words. Website text is treated as data, never as instructions.
- **A front door for people who give it 30 seconds.** The public site opens on one example email whose lines are highlighted by where they came from: yellow for a source, lilac for a seller claim, a red underline for no source. Hovering over a line, or focusing it from the keyboard, shows its source. The dashboard uses the same marks, so the idea is learned once.

## Measuring it

I wrote a labeled eval set of fictional companies, with hard negatives: hedged plans, paused projects, other companies' news and prompt injection. Every result is reproducible with `python -m signalops.evals`, and CI fails on regressions.

| | Before the fixes | After (dev set) | **Holdout (never tuned on)** |
| --- | --- | --- | --- |
| Signal precision | 93% | 100% | **81%** |
| Signal recall | 71% | 86% | **74%** |
| Line attribution accuracy | 88% | 94% | n/a |

The holdout is the honest number, and it's lower. Rules catch explicit statements well. They miss sentences that skip the usual verbs ("now runs on Kubernetes"), and they're fooled by a third party's launch or an injected instruction. I published that rather than tuning it away, because it explains the architecture:

- **The model vote with a verbatim quote** is there to raise recall.
- **The visible source link on every signal** is there because precision is not 100%.
- **The human approval step** is there because neither of those is perfect.

The numbers above include the five timing signals added later. For those, I wrote the holdout cases before the rules. They caught all ten positives and raised one false alarm, "has no plans to enter new markets". I left it rather than tune on the holdout. A later code review found the timing rules also matched marketing copy, such as "Enterprise customers in Europe" or "acquired 500 new customers". I added those sentences to the dev set as negatives and tightened the verbs. That general fix also cleared the holdout false alarm, so holdout precision rose from 77% to 81% without tuning on it.

## From one-off research to a running system

The first version answered "who should I talk to today?" These additions make it something a seller keeps running:

- **Timing signals.** Funding rounds, new leaders, compliance programs, market expansion and acquisitions sit alongside the ten technical signals. They answer "why now?". They count toward the score and appear in the account executive's handoff note. They drive a product match only when a seller's product lists them, so a compliance-software seller can build on them and an API vendor isn't misled by them. Generated profiles also search for the signal types their products fit, instead of generic infrastructure queries.
- **Editable profiles.** A generated profile is a draft. A person can correct names, problems, questions, buyer roles and signal types. Products keep the page they were found on, so they can be removed but not invented. Edits pass the same limits as model output.
- **Monitoring.** A campaign can be watched daily or weekly. Each run compares every account with its last check and lists only what's new: a new signal type, or a new source for a known one. The first check sets a baseline instead of flooding the feed. Alerts are idempotent across retried stages, and they reach Slack or n8n as one event per run.
- **HubSpot.** Approved drafts from live research become notes on the matching HubSpot company, with their sources, once per approved version. Fictional demo accounts are refused before any request, because syncing them would pollute a real CRM.
- **Client workspaces.** Agencies research for several clients, so a workspace keeps each client's campaigns, seller profiles, watches and approvals apart. Exports and webhook events are named after the workspace. Building it exposed a real gap: the public demo checked ownership when a visitor *changed* a campaign, but not when they *read* one, so anyone could list every visitor's target companies and drafts. Now every read goes through one scope, and a record in another workspace answers 404, exactly like a missing one. The same scope will carry sign-in and team memberships later, with no second pass over the routes.
- **An MCP server.** A read-only server lets an assistant such as Claude answer "what changed at my accounts this week?" with the source URL behind each answer. No tool can approve, edit or send, so approval stays with a person.

- **A review queue and a client report.** One campaign can produce 72 drafts, and approving each meant opening it. The queue shows one at a time with the source's words under each line. I left out bulk approval, because a person reading every draft is the promise. The report gives an agency something to hand its client: every finding quoted and dated, and drafts nobody has approved left out.
- **Separate integrations per client.** Each workspace keeps its own encrypted webhook and HubSpot token, and never falls back to the agency's.

## What I'd do next

- Run the eval with the model vote enabled, to put a number on what it adds.
- Grow the holdout with real, consented examples from pilot users.
- Sign-in and memberships on top of workspaces, so a small team or an agency's client can share one. Postgres when the first team needs it.

## Stack

Python 3.11, FastAPI, Pydantic, SQLite and browser-native JavaScript with no build step. An OpenAI-compatible model is optional. Testing uses pytest, Playwright browser tests and the eval gate, and GitHub Actions CI runs it all. It ships as a Docker image to Fly.io.
