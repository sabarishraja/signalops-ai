# Sending approved drafts to your stack

SignalOps posts every newly approved draft to one HTTPS endpoint that you choose. This guide covers what arrives, how to check it really came from your SignalOps, and how to receive it in n8n, Clay, Zapier, Slack or your own code.

## Turn it on

Set these on the server, then restart. Webhooks are always off in public demo mode, so visitors can't post into your tools.

```
SIGNALOPS_WEBHOOK_URL=https://your-endpoint.example/signalops
SIGNALOPS_WEBHOOK_SECRET=a-long-random-string   # optional, recommended
```

**Settings → Integrations** shows the last delivery and has a **Send test** button.

**Delivery:**
- runs after the approval is saved
- times out after 5 seconds
- retries once

A failed delivery never blocks an approval. Re-approving an already approved draft does not send it again.

## What arrives

Every event names the client workspace it came from (`workspace.id` and `workspace.name`), so an agency can send several clients' events to one endpoint and route them in n8n, Zapier or Clay. Slack messages add the workspace name to the headline.

A `POST` with `Content-Type: application/json` and this body:

```json
{
  "event": "draft.approved",
  "at": "2026-12-19T15:04:05+00:00",
  "workspace": {"id": "default", "name": "My workspace"},
  "account": {
    "name": "Aster Relay",
    "domain": "asterrelay.example",
    "score": 99,
    "priority": "high",
    "product": "Kong AI Gateway",
    "strongest_signal": "AI product launch"
  },
  "draft": {
    "id": "…",
    "channel": "email",
    "body": "Subject: Aster Relay and AI product launch\n\nHi team, …",
    "version": 1,
    "lines_traced": 4,
    "claim_lines": 4,
    "sources": [
      {"title": "Aster Relay launches …", "url": "https://asterrelay.example/news/…", "published_at": "2026-12-02"}
    ]
  }
}
```

About the fields:
- `lines_traced` of `claim_lines` is the draft's line coverage: how many claim lines trace to a source or a seller claim.
- `sources` are the pages the draft cites.

The **Send test** button sends `{"event": "test", "at": "…"}`.

### Monitoring changes

When a run of a campaign finds new signals or new sources (see Monitoring in the README), SignalOps posts one event for the whole run:

```json
{
  "event": "signals.new",
  "at": "2026-12-20T09:00:00+00:00",
  "workspace": {"id": "default", "name": "My workspace"},
  "campaign": "API & AI infrastructure signals",
  "alerts": [
    {
      "kind": "new_signal",
      "category": "Compliance program",
      "explanation": "The stored source describes compliance certification work.",
      "account": {"name": "Harbor Ledger", "domain": "harbor-ledger.example"},
      "sources": [{"title": "Security note · PCI DSS", "url": "https://harbor-ledger.example/pci", "published_at": "2026-12-05"}]
    }
  ]
}
```

`kind` is `new_signal` for a signal type the account didn't have, or `new_source` for a known signal with a page it didn't cite before. `sources` lists only the new pages. Route on the `event` field when one endpoint receives both events.

If the URL is a Slack incoming webhook (`hooks.slack.com`), SignalOps sends a formatted Slack message instead of this JSON.

## Check the signature

With a secret set, each request carries:

```
X-SignalOps-Signature: sha256=<hex HMAC-SHA256 of the raw request body, keyed with your secret>
```

Compute the HMAC over the **raw body bytes exactly as received**. If you parse the JSON and encode it again, the bytes can change and the check will fail. Compare in constant time.

Two tested verifiers ship in [`examples/webhook`](../examples/webhook):

- **[`verify.js`](../examples/webhook/verify.js):** `verifySignalOps(rawBody, header, secret)`, for Node.js or an n8n Code node.
- **[`receiver.py`](../examples/webhook/receiver.py):** a standard-library receiver you can run as is. It checks the signature and prints each draft with its sources.

`tests/test_examples.py` signs a real event with the app's own sender and checks that both verifiers accept it. They must reject a changed body, a wrong secret or a forged header.

## HubSpot

SignalOps can write to HubSpot directly, with no webhook in between.

1. In HubSpot, go to **Settings → Integrations → Private apps** and create an app with the `crm.objects.companies.read` and `crm.objects.companies.write` scopes.
2. Set `HUBSPOT_TOKEN` to its access token and restart SignalOps.
3. **Settings → Integrations** shows HubSpot as connected and records the last sync.

What happens on approval, for accounts from live research:

- **Company:** found by its domain (`POST /crm/v3/objects/companies/search`), or created with its name and domain.
- **Note:** one note on that company (association type 190, note to company). It holds the approved draft, the fit score and priority, the strongest signal, line coverage, and the cited sources as links.
- **Once per version:** re-approving the same version adds nothing. Editing and re-approving adds a new note for the new version.

Demo accounts are fictional, so they're never sent. A failed sync never blocks an approval: the error shows in Settings, and **Send to HubSpot** in the Outreach Studio tries again.

## Hunter

1. In Hunter, copy your API key.
2. Paste it in **Settings → Integrations** as **Hunter API key**. This needs `SIGNALOPS_SECRET_KEY`. For the default workspace you can set `HUNTER_API_KEY` instead.
3. Open a researched account and choose **Find contacts**. A search can use up to 5 Hunter credits.

Each workspace uses its own Hunter account. Hunter's [terms](https://hunter.io/terms-of-service) limit sharing an account and building competing services on it, so read them, and ask Hunter if you plan to resell. See [Contacts](../README.md#contacts) for what is stored.

## n8n

1. Add a **Webhook** node.
   - **HTTP Method:** POST.
   - **Raw Body:** turn it on under *Options*, so the original bytes are kept for the signature check.
   - Copy the production URL into `SIGNALOPS_WEBHOOK_URL`.
2. Add a **Code** node and paste the body of `verifySignalOps` from `verify.js`. Call it with the raw body, the `x-signalops-signature` header and your secret. Stop the workflow when it returns `false`.
   - The Code node needs `NODE_FUNCTION_ALLOW_BUILTIN=crypto` on the n8n instance.
3. Route on `draft.channel` or `account.priority`. Typical next steps:
   - a **Slack** message to the account owner
   - a **HubSpot** task or note on the company matched by `account.domain`
   - a row in **Google Sheets**

Raw-body handling differs slightly between n8n versions. Click **Send test** in SignalOps and check the node's output before relying on it.

## Clay

1. In a Clay table, add a **Webhook** source and copy its URL into `SIGNALOPS_WEBHOOK_URL`.
2. Approved drafts arrive as rows. Map `account.domain` to Clay's company domain column to enrich it (headcount, funding, contacts).
3. Keep `draft.sources` next to the draft. Reviewers can check each claim before a sequence goes out, which is the point of SignalOps.

Clay's webhook source does not check signatures. Use a long, unguessable webhook URL, or put n8n or your own receiver in front to verify first.

## Zapier

1. Trigger: **Webhooks by Zapier → Catch Raw Hook**. The raw variant keeps the body bytes for verification.
2. Add a **Code by Zapier** (JavaScript) step that runs the same HMAC check as `verify.js`, and a **Filter** step that continues only when it passes.
3. Continue to Slack, a CRM or email.

## Slack only

Set `SIGNALOPS_WEBHOOK_URL` to a Slack incoming-webhook URL. Each approval then posts:

- the account
- the score and priority
- the line coverage
- the draft
- linked sources

No receiver is needed.
