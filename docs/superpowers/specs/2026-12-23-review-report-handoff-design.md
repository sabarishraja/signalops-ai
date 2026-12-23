# Review queue, client report, sequencer export and backups

Date: 2026-12-23. Status: built while the owner was away. The choices marked "my call" are open to change.

## Why

A run of 12 accounts produces 72 drafts, and each one must be opened in the Outreach Studio to approve it. Agencies have nothing to show a client except a CSV of drafts. Approved drafts are one row per channel, but sequencers import one row per person. Nothing backs up the database.

## What

1. **Review queue** (`#review`, `GET /api/review`). Pending drafts, best account first, one at a time, with every line's source. The person approves, skips, or opens the draft in the Studio to edit.
2. **Client report** (`GET /api/campaigns/{id}/report`). A printable page: accounts, why now, quoted sources, product hypothesis, roles, next step, approved drafts.
3. **Sequencer export** (`GET /api/export?format=sequencer`). One CSV row per account with an approved email, follow-up or LinkedIn draft. Contact columns are present and empty.
4. **Backups** (`python -m signalops.backup`). A consistent, checked copy of the live database, keeping the newest few.

## Goals and limits

- Approval stays one draft at a time. There is no bulk approve, because "a person approves every draft" is the product's promise (my call).
- The report never contains pending drafts. It states how many are waiting (my call).
- Simulated accounts are labeled in the report, and their sources are not linked.
- Contact names and emails are never guessed. The person fills them in from their own data.
- All routes use the workspace scope, and records outside it answer 404. None spends credits.
- Backups are local files. Off-site copies (Litestream or S3) need the owner's choice of storage.

## Approaches considered

| Part | Chosen | Rejected |
| --- | --- | --- |
| Queue | One draft at a time | A long list of cards: easy to approve without reading |
| Report | Server-rendered HTML, printed to PDF by the browser | A PDF library: a new dependency for the same result |
| Export | A third `format` on the existing route | Direct sequencer APIs: need accounts, keys and contact data |
| Backup | SQLite's online backup API | Copying the file: can miss the WAL and corrupt the copy |
