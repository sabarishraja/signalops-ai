# Service guard: a ceiling on spending, clean suspension and a queue that survives

Date: 2026-12-25. Status: requested by the owner. Extends `2026-12-25-company-service-design.md`.
Everything here applies only with `SIGNALOPS_SIGNUPS=company`. Other modes are unchanged.

## 1. A daily cap for the whole server

Each company has a monthly limit, but many companies on one day can still run up a bill.

- `SIGNALOPS_SERVICE_DAILY_RUNS` (100) is the most live runs in one UTC day, all workspaces together, the operator's own
  included. `0` pauses live research. A profile drafted from a website counts, as it does for the company.
- It is one row in `usage`, counted in `Workflow.spend`, in the same transaction as the company's run. Either both
  are counted or neither is. Returning a run returns both, on the day and month they were taken.
- The company's own limit is checked first, so its message is about its own use when that is the reason.
- **Customers** get 429: live research is paused for today, none of their runs was used, when to try again. No numbers and
  nothing about other customers. **Scheduled checks** try again in an hour and are not marked as skipped.
- **The operator** sees "12 of 100 live runs today" on the Companies page, from `GET /api/operator/service`.

## 2. Suspending stops the work

In the transaction that suspends a company, its queued runs become cancelled and their live runs are returned. Its running
runs get the existing `cancellation_requested` flag, so they stop before the next stage. They stay charged, because they
have already spent credits. `runs.charged_on` holds the day a run was charged, so the right day and month are credited.
Reactivating does not restart anything: people retry the cancelled runs, and each retry is charged as usual.

## 3. The queue survives a restart

`Store.initialize(keep_queued=True)` leaves queued runs alone. After start-up, one worker for each slot takes the oldest
queued run until none is left. A run is charged when it is queued and never when it starts, so nothing is charged twice.
Runs that were in progress are marked failed as before, and can be retried. A server that is shutting down starts no
further queued runs. Choosing the next run and claiming it is now one transaction, so a run cancelled in between
cannot end the chain while others wait.

## 4. Closing an account does not reset the month

When deleting an account closes a company, `closed_allowances` keeps, for the website's domain and for the email
addresses of the person deleting and of whoever registered it: a hash with a random salt, the month, and the number of
live runs left. A company that registers with one of them in the same month gets at most that number. A suspended
company leaves 0.

- **Left, not used:** if the operator lowered a limit to 5, a count of 5 used would still leave 20 of a new 25.
- **It moves, it is not copied.** Registering sets every entry of that closed company to 0, so the domain and the address
  cannot each claim it. Closing the new company writes what is left then.
- **If the company goes on without the person who registered it**, the allowance stays with it, and 0 is kept for them.
- Entries are ignored once the month ends and deleted within minutes. The salt stops ready-made tables, not someone
  with the database who guesses an address, so the privacy page calls it a scrambled code and says it is kept.

## Limits

- On a stop signal, uvicorn lets background work finish before the app hears about the shutdown. A queued run that starts in
  those seconds and is then killed is marked failed and stays charged, like any interrupted run.
- Two people with different addresses and different domains are two companies. So are two people who register the same
  domain while both companies exist. The operator gets an email for each, and the daily cap bounds the cost.
- A suspended customer who deletes their account and registers again with the same address starts suspended. A hash of the
  address is kept for a year for this (`closed_suspensions`). A different address and domain is a new company.
