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
| Signals | Ten signal types. Rules match explicit statements; an optional model vote must quote the source verbatim. |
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
  - Ownership checks, a concurrency cap and a daily cleanup complete it.
  - The test suite blanks provider keys, so tests can never spend real credits.
- **Generated profiles are checked in code, not trusted.** A generated product must be named on the page it cites, or it is dropped. Only the ten known signal types are kept. Search queries come from fixed templates, and model-written phrases that reach later prompts or searches are reduced to plain words. Website text is treated as data, never as instructions.
- **A front door for people who give it 30 seconds.** The public site opens on one example email whose lines are highlighted by where they came from: yellow for a source, lilac for a seller claim, a red underline for no source. Hovering over a line, or focusing it from the keyboard, shows its source. The dashboard uses the same marks, so the idea is learned once.

## Measuring it

I wrote a labeled eval set of fictional companies, with hard negatives: hedged plans, paused projects, other companies' news and prompt injection. Every result is reproducible with `python -m signalops.evals`, and CI fails on regressions.

| | Before the fixes | After (dev set) | **Holdout (never tuned on)** |
| --- | --- | --- | --- |
| Signal precision | 93% | 100% | **73%** |
| Signal recall | 71% | 77% | **65%** |
| Line attribution accuracy | 88% | 94% | n/a |

The holdout is the honest number, and it's lower. Rules catch explicit statements well. They miss sentences that skip the usual verbs ("now runs on Kubernetes"), and they're fooled by a third party's launch or an injected instruction. I published that rather than tuning it away, because it explains the architecture:

- **The model vote with a verbatim quote** is there to raise recall.
- **The visible source link on every signal** is there because precision is not 100%.
- **The human approval step** is there because neither of those is perfect.

## What I'd do next

- Run the eval with the model vote enabled, to put a number on what it adds.
- Grow the holdout with real, consented examples from pilot users.
- Native HubSpot sync and scheduled monitoring, so signals arrive without anyone running a campaign.
- Signal types beyond infrastructure (funding, leadership changes, compliance deadlines), so generated profiles fit sellers outside technical tooling.
- Editing a generated profile in the app before running it.

## Stack

Python 3.11, FastAPI, Pydantic, SQLite and browser-native JavaScript with no build step. An OpenAI-compatible model is optional. Testing uses pytest, Playwright browser tests and the eval gate, and GitHub Actions CI runs it all. It ships as a Docker image to Fly.io.
