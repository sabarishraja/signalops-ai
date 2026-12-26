# Agents, grounds, sources and contacts

Date: 2026-12-25. Status: requested by the owner, designed and built in their absence. Part A of
`2026-12-25-product-plan.md`.

## Approaches considered

1. **Autonomous agents** that plan and use tools freely. Flexible, but cost and results are unpredictable, and "why did it
   do that" has no short answer. Works against the product's promise.
2. **Prompt-only agents**: a name and a prompt box. Easy, but they cannot run offline or be tested, and nothing ties an
   answer to a source.
3. **Scouts: configured agents inside the fixed workflow** (chosen). A company says what to look for. Code checks every
   finding against stored text. They run free by phrase, and better with a model.

## 1. Grounds

`Signal.grounds` holds, for each source: the sentence, and who found it (`rule`, `model`, `rule and model`,
`sample label` or `agent`). `Signal.points` is what it adds to the score. `Account.near_misses` keeps sentences that
matched a rule but were turned down, with the reason: hedged or paused, or addressed to the reader. At most ten.
The rules' decisions do not change, so the eval scores must not move.

## 2. Source visits and job boards

`Account.visits` records each place looked at in the latest research: kind (`company`, `news`, `jobs`), address, outcome
(`read`, `nothing`, `refused`, `failed`) and a short reason. It holds no page text.

A new reader finds a company's public job board from links on its own pages, following one careers link if needed, and
reads it through the vendor's public job-board API: Greenhouse, Lever and Ashby. Up to two relevant engineering roles, or
roles a scout asked about, become evidence that links to the job itself. A date is stored only when the vendor states a
publication date, which is Ashby. Nothing is stored when no role is relevant, and the visit says how many were read.

LinkedIn is never fetched. A pasted linkedin.com address is refused with the reason.

## 3. Scouts

A workspace keeps up to 20. Fields: name, what to look for, 1–10 phrases, which kinds of source, points (1–10), the topic as
drafts should call it, why it matters, and whether it is a timing signal. `search` lets it make one search of its own for
each account in live research.

- **Running.** Each scout in a campaign (up to 5) is a step of its own between Research and Signals. It finds sentences
  containing a phrase, skipping hedged ones. In live campaigns with a model it also asks once for quotes that answer "what
  to look for". A quote that is not word for word in the source is dropped. A model failure leaves the phrases.
- **Its signal** behaves like a built-in one: score, product match, drafts, monitoring. It supports any product in the
  campaign's profile, because the company chose to look for it.
- **Trying it** runs the phrases over pages already stored in the workspace. It is free and calls nothing.
- **Changing it** raises its version, and findings keep the version that made them. Paused scouts are skipped. A deleted
  scout leaves campaigns, and its past signals stay until the next run.
- **Cost.** At most one model call and one search for each scout and account. It is part of the run already charged.
- **Who.** Members and owners. Viewers can read. In the public demo a visitor's scouts are deleted with their data.

## 4. Seeing how agents perform

`GET /api/agents` lists the built-in agents and the workspace's scouts, with numbers from the workspace's own steps:
turns, failures, times a model turn fell back to rules, median time, model calls, tokens and searches, and the last turn.
Agents that find signals also show how many people marked right and wrong. The Writer shows drafts approved, and how many
of those were approved without an edit. A rate is shown only as "7 of 9", never as a bare percentage.

**Verdicts.** Anyone who can change the workspace may mark a signal right or wrong. A wrong one is left out from the next
run, until a source it had not cited appears. Nothing changes on the page before that run, and the page says so.

## 5. Contacts

`POST /api/accounts/{id}/contacts/find` asks Hunter's Domain Search for up to five people whose titles match the roles
suggested for the account. Only a person can start it; no run ever does.

- **Key:** the workspace's own, stored sealed like the HubSpot token. `HUNTER_API_KEY` works for the default workspace.
- **Shown:** name, title, address, Hunter's confidence, verification status and date, and the pages where Hunter saw the
  address. An unverified address is labelled so. SignalOps never builds an address from a pattern.
- **Choosing** one contact fills the name and email columns in the sequencer file. Without one they stay empty, as today.
- **Do not contact:** a workspace list of addresses and domains. They are dropped from results, removed if already
  stored, and never exported.
- **Cost:** the customer's Hunter credits. The button says so. A second search within 30 days needs a confirmation, and a
  workspace may make 50 searches a day.
- **Sample accounts** get fictional people at their reserved `.example` domains, labelled as simulated.
- **Off in the public demo,** except for sample accounts. Contacts are deleted with their account.
- **LinkedIn:** a link to its people search for the company and role, which the person opens themselves.

## 6. Finding companies with Hunter Discover

A live campaign without a list can use Discover when the workspace has a Hunter key, with or without web search. News
search goes first, because it brings a reason to write. Discover fills the places left. Its companies say they were
found by filters, and that a reason is still to be found.

## Limits

- Phrases match words, not meaning. The try-out exists for this.
- Verdicts measure agreement with the people in one workspace. They are not a measured accuracy, and the page says so.
- Hunter documents two different prices for Domain Search, so the app says "up to 5 credits".
- Hunter, Greenhouse, Lever and Ashby are tested against recorded shapes from their documentation, not live calls.

## Decisions after testing (2026-12-25)

The owner handed these four over. Each can be reversed.

- **Hedged statements (call):** the built-in rules and the model's quotes now get the check scouts use, on the whole
  sentence. The rules had the same gap: "we may launch" counted as a launch. Offline scores did not change on either set.
  It only takes signals away, so it needed no paid run. What it costs in recall with a real model is not measured.
- **Greeting (call):** the sequencer file opens with the chosen person's first name instead of "Hi team,". The approved
  draft in SignalOps keeps its text, because a contact can change after approval.
- **Shared sample (call):** in the public demo nobody can edit, approve or rewrite its drafts. Until now one visitor could
  put any words in front of the next. A free copy of their own keeps the review flow open to visitors.
- **Hunter (call):** each customer brings their own key, SignalOps never resells the data, and contacts stay optional. The
  owner should have Hunter's written answer before selling this feature.
