# Feedback on drafts

Date: 2026-12-24. Status: decided while the owner was away.

## Why

An agency writes in a client's name, so the client wants a say before anything goes out. A viewer can read drafts today but can only answer by email, away from the draft and the audit log.

## Decisions

- Anyone in a workspace, **including a viewer**, can leave feedback on a draft: a comment, or a request for a change. It is the only thing a viewer may write.
- **An open request holds approval.** Approving answers 409 until a member or owner resolves it. Resolving is one click and is recorded.
- **A request on an approved draft withdraws the approval**, in the same transaction, so it returns to the review queue and leaves the next export. The text and version stay. Anything already sent to a webhook or HubSpot is not recalled.
- **Owners are emailed about a request**, except their own, at most once an hour for each workspace. The email names the draft and links to the queue. It does not repeat the request.
- A comment never holds anything. Feedback stays with its draft across edits and records the version it was about.
- Limits: 1,000 characters, and 100 entries a draft.
- Only on servers with accounts, and only for people. An API key and a demo visitor cannot leave feedback.
- The author's name is looked up when read, like the audit log.

## Not in scope

Replies, and approval by the client. Approval stays with the team that sends the message.
