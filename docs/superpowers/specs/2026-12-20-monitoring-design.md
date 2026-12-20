# Scheduled monitoring: design

Date: 2026-12-20. Phase 4.

## Problem

A campaign is researched once. Buying signals are about timing, so the useful question a week later is "what changed?" Today a seller has to remember to rerun a campaign and then compare the results by eye.

## What it does

- A person can **watch** a campaign daily or weekly. A background scheduler reruns it when it is due.
- Each run compares every account's signals with what that account had before. Two things raise an **alert**:
  - **New signal:** a signal type the account did not have.
  - **New source:** a known signal is now backed by a source it did not cite before, for example a second funding article.
- The first time an account is researched sets its baseline and raises nothing, so watching a fresh campaign doesn't flood the feed.
- Alerts appear on a **Monitoring** page with links to the evidence, and an unread count shows in the sidebar. When the operator has set a webhook, each run with alerts posts one `signals.new` event (a formatted message for Slack).

## Design

- `signalops/monitor.py` holds the pure parts: `diff(account)` returns alerts and updates the account's `signal_history` (signal id → evidence ids seen) and `baseline_at`. `due()` and `tick()` find due watches and enqueue runs.
- The workflow calls `diff` in the Buying Signal Detection stage, after signals are detected. Alerts are written in the same transaction as the account. Alert ids derive from the run, account, signal and kind, so a retried stage can't duplicate them.
- Tables: `watches(campaign_id → campaigns, payload)` and `alerts(id, campaign_id → campaigns, created_at, read, payload)`. Both cascade when a campaign is deleted, so public-mode cleanup covers them.
- The scheduler is an asyncio task that ticks every 60 seconds (`SIGNALOPS_MONITOR_TICK`). A due watch whose campaign is already running is pushed to its next interval. If the site's concurrent-run limit is reached, the watch is retried on the next tick.
- Demo data: two fixture accounts have `followups`, simulated sources that appear only after the account has a baseline. A watched demo campaign therefore shows real alerts, labeled as simulated like every other demo source.

## Limits and safety

- Live watches spend search and model credits on every scheduled run. Self-hosted operators choose this. In public mode, only demo campaigns can be watched, and the shared sample cannot, because its reruns would reset every visitor's view.
- In public mode only a campaign's creator can watch it, unwatch it, or mark its alerts read.
- Monitoring never sends outreach. Alerts point to evidence, and drafts still need a person's approval.

## Changes after code review

- **Reviewed work survives reruns.** Drafts record a fingerprint of their sources, product hypotheses and roles. A rerun with the same inputs keeps approvals and edits, and spends no model calls. New inputs rebuild the drafts for review.
- **The scheduler isolates failures.** Each watch is re-read before it runs and updated, never upserted, so a watch that was just removed is not re-created. A campaign deleted mid-tick no longer strands the runs that tick already queued.
- **Delivered once.** Alerts are marked as handed to delivery, so retrying a run doesn't post them again.
- **Public mode:** watches and alerts are scoped to the visitor's own campaigns plus the shared sample, and "mark all read" covers only the visitor's own. Visitor campaigns last a day, so they're watched hourly. Hourly checks are offered only for offline demo campaigns.
- **Old news isn't new.** In live research, a source published more than 60 days before the check is recorded but raises no alert.

## Out of scope

Email digests, per-signal subscriptions, and CRM sync of alerts. The webhook covers delivery to Slack, n8n and Zapier for now.
