# Phase 1 groundwork

Date: 2026-12-30. Part of phase 1 in `2026-12-29-enterprise-plan.md`: what design partners need that does not wait for a domain, an email provider or keys. Nothing here changes the public demo unless a setting is made.

## 1. What research costs, and a limit in dollars

Runs are capped, money is not. Provider limits may only warn, so SignalOps keeps its own count.

- `signalops/costs.py` turns each answered provider call into an estimate: tokens at the model's price, searches at one credit each. Known price: `gpt-4o-mini` ($0.15 in, $0.60 out for a million tokens). `SIGNALOPS_PRICE_INPUT`, `SIGNALOPS_PRICE_OUTPUT` and `SIGNALOPS_PRICE_SEARCH` ($0.008) replace them. An unknown model without prices is charged $10 and $40, so the limit comes too early, not too late.
- An answer without a token count is charged for the text sent and the longest answer allowed.
- Table `spending(day, owner, micros, model_calls, searches)`. `owner` is the company, or the workspace when there is none. It has no foreign key: deleting a company must not lower what was spent. It holds an id and numbers only.
- `SIGNALOPS_MONTHLY_BUDGET` is in dollars for a UTC month. Not set: no limit. A live run starts only if what was spent, plus $1 for every live run waiting or running, plus $1 for this one, fits. So the limit is not knowingly passed. The refusal is a `ServiceFull`: scheduled checks try again by themselves and nothing is charged.
- The operator sees the month's estimate and limit on **Companies**, and each company's estimate. Customers do not. An alert goes out at 80%.
- Every model call gets a longest answer. Account discovery, the Writer and the Fact-checker had none.
- `SIGNALOPS_SERVICE_DAILY_RUNS` defaults to 20, not 100.

**Limits:** a call that never answered is not counted, though the provider may charge for it. The provider's own limit stays the backstop.

## 2. Measurements

The plan's triggers (a worker process, Postgres) name times that nothing measures.

- `signalops/measure.py` counts in memory, in fixed buckets, and the loop adds the counts to `measures(day, name, bucket, count)`. No address, path, person or company is kept. Rows go after 400 days.
- Measured: reading requests to the API and the pages; the same while a run is active; how long a write waits for the database; how long a run waited in the queue; how long it took. Counted: answers of 500 and above, and runs cut off by a restart.
- **Companies** shows the last 7 days as "95% within", which is the bucket's upper edge, so the truth is that or better.
- A restart loses at most the last minute.

## 3. Hunter is off where companies register

Its terms forbid building a similar service without written consent. With `SIGNALOPS_SIGNUPS=company`, Hunter is off for everyone unless `SIGNALOPS_HUNTER=1`. Saved keys stay saved but unused, and Settings does not offer the field. Other modes keep it.

## 4. A private address

`SIGNALOPS_SUPPORT_EMAIL` is shown on `/privacy` and `/security` when it is set. Without it, both keep pointing to GitHub issues. The people researched can write there too.

## 5. Terms, and a record of who accepted them

- `SIGNALOPS_TERMS_FILE` names a text file whose first line is `Version: <name>`. The text is the owner's: SignalOps ships none, because it needs a contracting party and a lawyer. `/terms` shows it, escaped. Without the setting there is no page and nothing is asked. A setting that cannot be read stops the server from starting.
- With terms, registration has a second box, "I accept the terms on behalf of my company", and is refused without it or with another version than the current one.
- Table `terms_accepted(company_id, version, accepted_at, person_id)`. The console and the company's own details show it. Closing the company deletes it with the company.
- Not built: asking existing companies to accept a new version. There are none yet.

## 6. Isolation on every route

A test walks every route the app has, as a second company, with ids of the first. A new route fails the test until it is covered.

## Database

Version 2 adds three tables and changes none, so the release before it can still use the database.
