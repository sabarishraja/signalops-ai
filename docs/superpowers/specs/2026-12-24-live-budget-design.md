# A monthly limit on live research for each workspace

Date: 2026-12-24. Status: decided while the owner was away.

## Why

Live research costs search and model credits. On a team's own server nothing limits it: one watched campaign keeps spending every day, and an agency cannot see which client it was for. This has to exist before provider keys go on.

## Decisions

- **Unit: a live run.** One campaign run, one retry, one import into a live campaign, or one profile built from a website. The daily limits already count this way. It is not money, and the page does not claim it is.
- **Counted by calendar month (UTC)** in `live_usage(workspace_id, month, count)`, for every workspace, with or without a limit. Deleting a campaign does not give runs back.
- **The limit** is `workspaces.live_limit`: empty for none, 0 to pause live research, at most 10,000. Only an owner sets it. The change is recorded in the audit log.
- **Enforced inside `Workflow.enqueue`**, in the transaction that queues the run. Runs by people, by API keys and by the monitoring schedule all pass through it, and two at once cannot both take the last one. Imports and profiles reserve first and are refunded if they fail.
- **Over the limit:** a person gets HTTP 429 with the limit and the month it resets. A scheduled check is skipped until its next turn, and Monitoring says so.
- **Offline demo runs** are free and never counted.
- Anonymous demo visitors have no workspace row and keep their daily limits.

## Rejected

- Money amounts: providers price differently and prices change, so the number would be wrong.
- Counting from the `runs` table: deleting a campaign would hand the budget back.
