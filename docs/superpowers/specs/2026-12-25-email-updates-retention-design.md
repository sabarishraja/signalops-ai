# Email updates and data retention

Date: 2026-12-25. For servers with accounts on. A plain install and the anonymous demo are unchanged.

## Goal

People hear when there is something to do without keeping the app open, and owners decide how long research is kept.

## Email updates

**First run.** When the first campaign run a person starts in a workspace finishes, they get one email: accounts
researched, drafts ready for review, accounts held, and a link to that workspace's review queue.

- "Finishes" means completed, partial or failed. A failed run says so. A cancelled run sends nothing, and the person's
  next run takes its place.
- Runs started by a schedule or an API key belong to nobody, so they send nothing.
- People who had already run a campaign in the workspace before this feature get no email.

**Weekly digest.** Mondays at 08:00 UTC: new signals and new sources since the last digest (as on the Monitoring page,
so an account's first check is only a baseline), drafts waiting and live runs used. No changes, no email.

- **Off by default.** The people here include clients invited to look at one workspace, who did not ask SignalOps for
  mail. A weekly email nobody chose teaches people to mark sign-in links as spam. The first-run email and Your account
  say how to turn it on.
- It covers every workspace the person is in at that moment, one section for each that changed.
- **Unsubscribe:** each digest has its own random token, stored as a SHA-256 hash and kept for a year. The link opens a
  page with one button, because scanners open links; the POST turns the digest off, signed out or not. The same address
  is in `List-Unsubscribe` with `List-Unsubscribe-Post`, so mail apps can offer their own button. The token is in the
  query string, where a mail app needs it, so it can reach a server log. All it can do is turn one person's digest off.

**Rules for both**

- **Checked at send time.** Workspaces come from `store.roles` in the transaction that claims the email. A removed
  member, a deleted account or a suspended company gets nothing. Viewers can read all that these emails count.
- **At most once.** The claim is committed before the message is handed to the mail server. A crash in between loses that
  email and never repeats it. When the mail server refuses a digest, the next one covers its week too.
- **Never in a run's way.** The monitor's loop starts the mail pass in its own thread, one at a time, after it has
  queued the due checks. A run never waits for it.
- **Names are untrusted.** Company, campaign and workspace names pass through `mailer.safe_name` after look-alike dots
  and invisible characters are normalised. A name that reads as a link is left out. Page text, explanations and source
  links are not in the email at all.

## Data retention

An owner chooses in Settings: keep campaigns forever (default), or delete a campaign with everything under it after 30,
90, 180 or 365 days without activity.

**Activity** is the latest of:

- the campaign being created, run, retried, cancelled, given new sources, watched or no longer watched
- a run starting or finishing, including scheduled ones
- a draft being written, edited, approved or put back, or sent to HubSpot
- feedback being left or resolved
- the workspace's company being reactivated after a suspension, so a pause does not count against it

Opening, exporting and changing a seller profile are not activity. A watched campaign is always active. The built-in
sample is never deleted.

- **Seen before saved.** Choosing a period lists what the first pass would delete, and saving asks again if that is
  anything.
- **A day to change your mind.** The first pass is 24 hours after the setting changes, then daily. The time is stored
  with the workspace, so restarts and a sleeping machine do not skip or repeat it.
- **Small transactions.** One campaign each. Each transaction checks the setting, the campaign's activity and the
  workspace's runs again. A workspace with a queued or running run waits for the next tick.
- **Recorded.** The same transaction writes the campaign's name and its counts of accounts, drafts and runs to the audit
  log, as "SignalOps".
- **Kept:** monthly run counts, seller profiles, people and the audit log.
- **Suspended companies** lose nothing while suspended.

## Architecture

    monitor loop (main.watch_loop) -> queue due checks -> upkeep thread, one at a time
                                                            |-- retention.tick   one campaign per transaction
                                                            '-- updates.tick     claim, then send
    update_routes.py   /api/me/digest, /unsubscribe, /api/workspaces/{id}/retention
    store.py           digests, unsubscribe_links, first_runs; workspaces.keep_days and retention_at
    web/updates.js, web/retention.js, web/unsubscribe.html

## Rejected

- **Sending from the run's own thread:** a slow mail server would hold a run slot.
- **Retrying a failed email:** some mail servers fail after accepting the message, so a retry can be a duplicate.
- **Deleting as soon as the setting is saved:** one wrong choice in a list would be final.
