# SignalOps AI

[![CI](https://github.com/sabarishraja/signalops-ai/actions/workflows/ci.yml/badge.svg)](https://github.com/sabarishraja/signalops-ai/actions/workflows/ci.yml)

**Know what backs every line before you send it.**

**Site:** <https://signalops.sabarishraja.com>. Company registration is built but not open there yet. A sample workspace with fictional companies is at [/app](https://signalops.sabarishraja.com/app), and [/app?tour=1](https://signalops.sabarishraja.com/app?tour=1) opens it with a one-minute [tour](#the-tour).

**Try it as a company on your own computer:** `python tools/company_trial.py` starts the full service, from registration to approved drafts. Emails appear in the terminal, and it uses no paid provider unless you add `--with-keys`.

SignalOps researches target accounts from public sources, finds buying signals and drafts outreach. Every claim in a draft links back to the page it came from. Nothing is sent automatically: a person reviews, edits and approves each draft.

It's built for founders who still do the selling, and for small GTM agencies who research accounts for several clients. Read the [case study](docs/case-study.md) for the design decisions and measured accuracy.

![Review queue: each line of a draft has a label, and the source or seller claim behind it sits beside it. One line has no source](docs/screenshots/review-queue.png)

## How it works

1. **Pick a seller and an audience.** A campaign names the seller profile (whose products you're selling) and filters such as industry, geography, company size, or a list of companies and URLs.
2. **Discover and research.** The agents find candidate companies, then fetch public pages and recent news for each one. Every source is stored with its URL, excerpt and retrieval time. When a company's own site links to a public job board (Greenhouse, Lever or Ashby), up to two relevant open roles are read too. The account page lists every place the agents looked and what came of it, including pages a site's robots rules refused.
3. **Detect signals.** Rules find fifteen kinds of buying signals. Ten are technical, such as an AI launch, API expansion, platform hiring or a Kubernetes rollout. Five are timing signals, business events that say why now: a funding round, a new leader, a compliance program, a market expansion or an acquisition. A launch or business event from over a year ago does not count, and neither does a large vendor's own news quoted on a partner's site. An optional model can add signals, but only with an exact quote that it can tie to a stored source. The account page marks the sentence each signal rests on, says whether a rule or a model found it, and lists sentences that looked like a signal but were turned down, with the reason. [Agents you make](#agents) can look for more.
4. **Match and prioritize.** Signals map to the seller's products, with a problem hypothesis, a discovery question, a disqualifier and the roles to contact. A six-part score ranks the accounts.
5. **Draft, fact-check, revise.** An agent crew writes and checks the outreach. A **Writer** drafts six channels: email, LinkedIn, cold call, follow-up, objection handling and handoff. An independent **Fact-checker** then labels every line:
   - **Source:** the line comes from a stored source, and links to it.
   - **Seller claim:** the line restates the seller's product hypothesis.
   - **Question or framing:** the line makes no claim.
   - **No source:** nothing backs the line.

   Unsupported lines and failed checks go back to the Writer for one revision. With a model configured, live campaigns use the model as Writer and as a second fact-checker, which can only take support away from a line, never grant it. It copies your own sentences about the product instead of rewording them. If a draft still has an unsourced line after its revision, the template for that channel is used. Each account is capped at 4 model calls. Offline, the same crew runs with templates and rules. **Agents → Activity** shows each agent's turn.
6. **Review and export.** **Review** shows waiting drafts one at a time, best account first. Each line sits between its label and what backs it. Approve, skip, or open the draft in the Outreach Studio.
   - **Editing:** the Studio edits each line in place. An edited line loses its label until you save it and the checker reads it again.
   - **A line with no source:** remove it, reword it from a stored quote, or confirm it. A draft with an unsourced line can only be approved after you confirm that exact line, and the draft records what you confirmed.
   - **Undo:** an approval can be undone while no webhook or HubSpot is connected. After that it has already left.
   - **No reason to write:** an account with no signal is held as one stop that asks for a better source.

   - **Writing rules:** in **Settings**, list phrases to avoid, set the most words in an email, or turn off exclamation marks. A draft that breaks a rule is held and says why. See [Writing rules](#writing-rules).

   There is no bulk approve, on purpose. Then export approved drafts, or print a client report.

Every stage is recorded in an activity timeline. Failed stages can be retried without redoing the ones that finished.

## Agents

The **Agents** page shows who works on a campaign: the eight built-in agents, what each one reads, what it bases a result on, its limits, and what it has done in this workspace over its latest 2,000 turns. Results are counts, such as "found something in 7 of 9 turns", never a score.

**Make your own agent** to look for one thing that matters to you, such as a pricing change or a new partner:

- **What it does.** It reads the pages the Research agent stored and quotes the sentence it found. It cannot open pages, run tools or contact anyone. If you allow it, it gets one news search of its own for each account.
- **How it decides.** You give it up to ten phrases. With a model connected, the model may add sentences, but only ones that stand word for word in the source. Plans, forecasts and hedged statements are turned down.
- **Try it first.** Trying an agent on the pages already stored is free and shows what it would find and what it would turn down.
- **Put it to work.** Choose up to five agents on a campaign. What they find counts towards the score and can be used in drafts, with its source.

**Marks.** On an account, mark a signal **Right** or **Wrong**. From the next run a wrong signal is left out, until it has a source it had not cited. A mark also has the drafts written again on that run. Marks are counted for the agent that found the signal. They show whether your team agrees with an agent. They are not a measured accuracy, and the evals below don't cover agents you make.

**Check an edit against your marks.** When you edit an agent you made, **Try it on stored pages** also shows what the new phrases do to the signals your team marked: how many right ones they still find, how many wrong ones they leave out, and the same for the saved version. Each mark keeps the sentence it judged, so this works after the page has changed. It is free, checks only the phrases, and doesn't show how the agent does on new pages.

## Writing rules

The Fact-checker says whether a line is true. Writing rules say whether your company would write it. Each workspace has its own set in **Settings → Writing rules**:

- **Phrases to avoid,** up to 40. A phrase matches whole words, in any letter case.
- **Most words in an email or follow-up,** from 30 to 125.
- **No exclamation marks.**

Rules are checked by code, so the result is the same every time and costs nothing. Saving them checks every waiting draft at once and says how many are held. Reword the line in the Studio to release a draft. Approved drafts stay approved. The AE handoff is an internal note, so it is not checked. With a model connected, the Writer is given the rules and gets its one revision to fix what broke them. A revision that follows the rules but loses a source is not kept.

## Contacts

Research suggests roles, and **Find contacts** on an account asks [Hunter](https://hunter.io) who holds them. Each workspace connects its own Hunter key in **Settings → Integrations**, and a search uses that account's credits. Check Hunter's terms for your use before you rely on it.

- **Only when you ask.** No run ever searches for people, and a repeat search within 30 days asks first.
- **What you see:** the name, title and address, Hunter's confidence, whether the address was checked, and the pages where Hunter saw it. SignalOps never works out an address.
- **You choose.** The sequencer file is addressed to the person you chose, and to nobody if you chose nobody. There, “Hi team,” becomes “Hi” and their first name. A greeting you rewrote stays as you wrote it.
- **Do not contact.** An address or a whole domain on this list is never stored or exported.
- **LinkedIn is never read.** Each role has a link that opens a LinkedIn people search in your own browser.
- **Finding companies.** With a Hunter key and no list of companies, a campaign's filters also go to Hunter Discover.

Sample companies have simulated contacts. Real ones are off in the public demo.

## Accuracy

The claims are measured, not asserted. `evals/` holds labeled cases about fictional companies, including hard negatives: hedged plans, paused projects, other companies' news and prompt injection. `python -m signalops.evals` prints the report, and CI fails if a score drops below `evals/baseline.json`.

Offline results (rules only, no model):

| Measure | Dev set | Holdout |
| --- | --- | --- |
| Signal precision | 100% (86 excerpts) | **81%** (35 excerpts) |
| Signal recall | 86% | **74%** |
| Line attribution accuracy | 95% (37 lines) | n/a |
| Unsupported lines caught | 100% | n/a |

The dev set was used while fixing the rules. The holdout was written afterwards and is never used for tuning, so it's the fairer number.

- **What the rules miss:** statements that skip the usual verbs ("now runs on Kubernetes"), and paraphrases. That gap is why live campaigns add a model as a second vote, with a verbatim quote required.
- **What the rules wrongly count:** another company's launch, a reversed project from years ago, and a prompt-injection line. Timing rules also skip copy addressed to the reader ("secure your seed funding") and claims about a vendor's own customers.

That's why every signal links to its source and a person approves every draft. To measure the model vote with your own key, run `python -m signalops.evals --model`. Reports are saved in `evals/results/`.

## The tour

`/app?tour=1` walks through four real screens of the sample: the reason to write, the email beside its sources, a company where nothing was found, and the approval. It is the link to share: LinkedIn and others show it as a card with a picture of a checked email. The front page's sample section and the demo's overview offer it too. The address holds the step, so reloading and going back work, and nothing about it is stored or counted. It uses simulated companies only, so a company that registered never sees it.

## Exports and client reports

**Export** in the top bar offers:

- **Approved drafts** as CSV or JSON, one row per draft.
- **A sequencer file,** one row per account, with separate subject and body columns for the email and follow-up, plus the LinkedIn message. It holds approved drafts only. The name and email are those of the [contact](#contacts) you chose. They are empty when you chose nobody, because SignalOps doesn't guess people.

**Client report** on a campaign opens a printable page: ranked accounts, why now, the quoted sources with dates, the product hypothesis, roles, the approved drafts with a label on every line, and what is still to confirm. Type your agency's name and choose a logo at the top; both stay in your browser and are never uploaded. Pending drafts are counted but never shown. Use **Print or save as PDF** to send it.

## Results

SignalOps does not send messages or read your mail, so a person records what happened. Open an approved email, LinkedIn message, cold call or follow-up in **Outreach Studio** and choose one: **Sent, no answer yet**, **Replied**, **Meeting booked** or **Said no**. You can change it or clear it. It asks for no names and no notes.

**Results** counts these by the signal that was strongest at the time and by channel. A share appears only from 20 sent messages in a row of the table. Below that the row says **Too few to compare**. The numbers do not show that a signal caused a reply. Simulated companies are left out as soon as a live campaign is in view.

A record stays when research runs again, when the draft is rewritten and when an approval is taken back, because the message had already gone out. There is one record per message: to record a rewritten version instead, clear the old one first. Record a message soon after you send it: a first record needs the approved version, so if research rewrites the draft first, it can no longer be recorded. Everything recorded is in the workspace download and goes when its campaign is deleted. Where there is an audit log, its entry about the recording stays.

## Seller profiles

A seller profile is one JSON file. It holds the seller's name, website and description, the domains to leave out of discovery (the seller itself and its competitors), discovery search templates, and products. Each product lists:

- the signal categories it answers
- a problem hypothesis and the value it offers
- a discovery question and a disqualifier
- the personas who buy it

Two profiles ship in `signalops/sellers/`:

- **Kong:** API and AI gateways. This was the original use case.
- **Lumen Telemetry:** a fictional observability vendor that shows how another seller is described.

To add your own, put profiles in a folder and set `SIGNALOPS_SELLER_DIR` to it. They are validated at startup.

### Build a profile from your website

**Your company** in the app builds a profile from a company's public website. This needs `OPENAI_API_KEY`. SignalOps reads the home page and up to three product pages, and the model drafts the profile:

- products, with descriptions, problems, value, discovery questions and disqualifiers
- buyer roles
- the signal types to look for

The draft is kept only where the pages support it:

- **Grounding:** each product must be named on the page it cites. That page is shown as its source.
- **Signal types:** only the fifteen known types are allowed.
- **Searches:** queries come from fixed templates, one for each signal type the products fit, most common first. Phrases the model writes are reduced to plain words before they reach a prompt or a search.

A generated profile is a draft. **Edit profile** corrects names, problems, questions, buyer roles and the signals each product fits; searches are rebuilt from the chosen signals, and each product keeps the page it was found on, so products can be removed but not invented. Editing is free. A profile can be deleted once no campaign uses it.

One profile costs one model call. In public mode it counts as one live run, profiles are private to the visitor who built them, and they are deleted after a day. Timing signals (funding, leadership, compliance, expansion, acquisitions) let profiles work for sellers outside infrastructure, such as compliance, security, HR or finance software.

## Monitoring

Buying signals are about timing, so the useful question a week later is "what changed?" Choose **Watch** on a campaign to rerun it daily or weekly. Every run, scheduled or not, compares each account with its previous check:

- **New signal:** a signal type the account did not have before.
- **New source:** a known signal now backed by a page it did not cite before.

The first check of an account sets its baseline and raises nothing. Changes appear under **Accounts → Monitoring** with links to their sources, and an unread count shows on **Accounts** in the menu. With a webhook configured, each run that found changes posts one `signals.new` event, or a formatted Slack message. Watched live campaigns spend search and model credits on every check. The public demo lets visitors watch only their own offline demo campaigns. In the offline demo, two accounts gain a simulated source after their first check, so a second run shows what an alert looks like.

![Monitoring page listing a new compliance signal at Harbor Ledger and a new source for Aster Relay's AI launch](docs/screenshots/monitoring.png)

## Client workspaces

A workspace keeps its own campaigns, generated seller profiles, watches, alerts and approvals. Agencies can keep one per client, and exports are named after the workspace (`signalops-acme-corp-outreach.csv`), so files for different clients don't mix.

- **Locally,** the client menu at the top of the sidebar lists workspaces, switches between them and creates new ones. **Settings → Workspace** renames or deletes the current one. Deleting removes everything in it. `My workspace` always exists and holds the sample.
- **API clients** choose a workspace with the `X-SignalOps-Workspace` header; the dashboard uses a cookie. A record in another workspace answers 404, as if it did not exist.
- **In the public demo,** each visitor gets one private workspace. Other visitors can't see your campaigns, accounts, drafts or exports. The sample is shared, so nobody can change its drafts, marks or contacts. **Make my own copy** gives a visitor the same companies to edit and approve.

A local install has no sign-in: whoever runs it can open every workspace. To share one server with a team, turn on accounts.

## Accounts and teams

Set `SIGNALOPS_ACCOUNTS=1` to ask people to sign in. Accounts are off by default.

- **Signing in:** SignalOps emails a link that works once, for 15 minutes. There are no passwords.
- **Joining:** by invitation, unless you set `SIGNALOPS_SIGNUPS=open`. The person in `SIGNALOPS_OWNER_EMAIL` signs in first and invites the rest from the **Team** page.
- **Scripts and assistants:** an owner can make an API key for one workspace. Send it as `Authorization: Bearer so_…`.
- **Your data:** an owner can download everything in a workspace as JSON, and anyone can delete their account.

| Role | Can |
| --- | --- |
| Viewer | Read, export and leave feedback on drafts. For a client who wants a say |
| Member | Also research, edit, approve and watch, and create workspaces |
| Owner | Also manage people, API keys and integrations, rename or delete the workspace, and read the audit log |

**Feedback:** anyone in the workspace can comment on a draft or ask for a change. A request for a change holds approval until a member or owner resolves it. If the draft was already approved, the approval is withdrawn. Owners get an email about requests, at most one an hour for each workspace.

**Email updates:** when the first run you start in a workspace finishes, you get one email with the accounts researched, drafts ready and accounts held. **Your account** also has a weekly email, off until you turn it on. On Mondays at 08:00 UTC it lists new signals and sources in your workspaces, drafts waiting and live runs used. A week without changes sends nothing, and each email has a link that stops it without signing in.

**Data retention:** campaigns are kept forever unless an owner chooses otherwise in **Settings → Keep campaigns**: 30, 90, 180 or 365 days without activity. Runs, edits, approvals, feedback and recorded results count as activity, and watched campaigns are never deleted. Settings shows what would be deleted before you save, and nothing is deleted for the first 24 hours. Each deletion is in the audit log with its counts. Monthly run counts, seller profiles and the log itself are kept.

The **Audit log** lists who created, ran, edited, approved and exported what, and when. An approval is saved together with its entry, including how many lines were confirmed without a source. The app has no way to edit an entry. A local install keeps the log too, under "Local user".

To try accounts on your own computer without a mail server, put these in `.env`. Sign-in links are printed in the server's output.

```
SIGNALOPS_ACCOUNTS=1
SIGNALOPS_BASE_URL=http://localhost:8784
SIGNALOPS_OWNER_EMAIL=you@example.com
SIGNALOPS_EMAIL_CONSOLE=1
```

## Run it as a service for companies

Set `SIGNALOPS_SIGNUPS=company`, with accounts on, and SignalOps becomes a service that companies register for. The person in `SIGNALOPS_OWNER_EMAIL` is the operator. The public demo must be off: the server refuses to start with both.

1. **Register.** At `/register`, a company gives its name, website, industry, size and country, and the name, job title and work email of the person responsible for its account. That person confirms that they may register it. The company is created when the emailed link is used, and the operator gets an email.
2. **Set up.** The owner describes one product, or has it drafted from the website when a model is configured, then names the companies to research.
3. **Research starts.** The agents read the companies' public pages, now and every week if chosen, and drafts arrive in the review queue. Customers never see sample data or another company's work.

**The operator** opens the app on **Companies**: who registered, how far they got, people, live runs used and last activity. From there they can change a company's monthly runs, suspend it or reactivate it. The console shows the details each company gave, its responsible person and counts, never research or drafts, and each change appears in the customer's own audit log.

- **Company details:** owners of the company's first workspace change them in **Settings**, and hand the responsible role to another owner there. Everyone else in that workspace can read them. People invited only to another workspace can't. Deleting the responsible person's account removes their name and job title. Companies that registered before these were asked for can add them.
- **Limits:** a new company gets `SIGNALOPS_COMPANY_RUNS` live runs a month (25), shared by its workspaces. Closing an account and registering again in the same month with the same website or address does not start a new allowance.
- **Daily cap:** the whole server starts at most `SIGNALOPS_SERVICE_DAILY_RUNS` live runs each UTC day (20), and `0` pauses live research. The operator sees today's use on **Companies**. A customer who is refused is not charged, and scheduled checks try again within the hour.
- **Limit in dollars:** each search and model call adds its estimated cost to the month. A live run starts only while the month's total, with $1 kept for every run under way, stays within `SIGNALOPS_MONTHLY_BUDGET`. **Companies** shows the estimate for the server and for each company. It is an estimate, so also set a limit at each provider.
- **How the service is doing:** **Companies** shows, for the last seven days, how long pages, runs and database writes took, and how many requests or runs failed on our side. Only counts are kept.
- **Contracts:** the operator records each company's plan, first and last day and invoice reference on its page. The company's owners see them in Settings. The operator gets an email 60, 30 and 7 days before the last day, and on it. Nothing stops by itself.
- **Closing a company:** an owner of its first workspace can close it in **Settings**, or the operator can in the console. Seven days later everything in it is deleted, with the accounts of people who are in no other workspace. Until then it works as before, can be kept, and can be downloaded in one file. Encrypted backups hold a copy for up to 30 days.
- **Terms:** put your own text in `SIGNALOPS_TERMS_FILE`. It is shown at `/terms`, and a company has to accept that version to register. Its details and the console show which version, and when.
- **Hunter** is off for companies unless `SIGNALOPS_HUNTER=1`, because its terms ask for written consent first.
- **Queue:** runs wait for a free slot instead of being refused. A company can have three waiting or running. Waiting runs survive a server restart. Suspending a company cancels its waiting runs and returns them, and its running ones stop at the next stage.
- **Live research needs sources.** Without `TAVILY_API_KEY`, customers should paste page links: a bare domain finds little.
- **Not included yet:** billing, and asking registered companies to accept new terms.

### Single sign-on

A registered company can sign in through its own OpenID Connect provider. SignalOps uses standard discovery, which Okta, Entra ID and Google Workspace publish. So far it has been tested only against a simulated provider, not against those three.

1. **The company proves its email domain.** An owner enters it in **Settings → Single sign-on**, adds the DNS record shown there and presses **Check**. The operator can also approve a domain by hand in the console. Until then single sign-on stays off. A domain belongs to one company, and mailbox domains such as `gmail.com` are refused.
2. **An owner of the company's first workspace** adds a web application at the provider with the redirect address shown in **Settings → Single sign-on**, then saves the issuer, client ID and client secret. The server needs `SIGNALOPS_SECRET_KEY` to store the secret.
3. **People enter their work email** on the sign-in page and choose **Continue with single sign-on**. Someone new joins the first workspace as a viewer, or as a member if the owner chose that. Someone who was removed is not added again until an owner invites them.

- **Issuers:** `https://yourcompany.okta.com` for Okta, `https://login.microsoftonline.com/<tenant id>/v2.0` for Entra ID, `https://accounts.google.com` for Google Workspace. In Entra ID, add the optional `email` claim to the ID token.
- **Requiring it:** after one successful sign-in, the owner can turn off emailed links for the approved domains. If the provider stops working, the operator can turn them on again from the console.
- **Sessions** from single sign-on last 24 hours. Turning someone off at the provider therefore takes up to a day. Removing them on the **Team** page is immediate.

## Ask an assistant: MCP server

`python -m signalops.mcp_server` starts a read-only [MCP](https://modelcontextprotocol.io) server over stdio. It lets an assistant such as Claude Desktop or Claude Code answer "what changed at my accounts this week?" or "brief me on Harbor Ledger" with the source URLs behind each answer. It calls a running SignalOps (`SIGNALOPS_URL`, `http://127.0.0.1:8784` by default) and needs no extra packages. Set `SIGNALOPS_WORKSPACE` to a workspace id to read a client workspace instead of the default one, and `SIGNALOPS_API_KEY` to a viewer key when the server has accounts.

| Tool | Returns |
| --- | --- |
| `list_campaigns` | Campaigns, their seller profile and watch schedule |
| `top_accounts` | Accounts ranked by fit, with product and strongest signal |
| `account_brief` | Signals with sources, product hypothesis, roles, score breakdown and next step |
| `recent_changes` | New signals and new sources from monitoring |
| `draft` | A draft with the source of each line |

No tool approves, edits or sends anything. Approval stays with a person in the app. To add it to Claude Code, run this from the project folder:

```powershell
claude mcp add signalops -- python -m signalops.mcp_server
```

## Run locally

You need Python 3.11 or newer. The offline demo needs no API keys.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn signalops.main:app --host 127.0.0.1 --port 8784
```

Open <http://127.0.0.1:8784> for the front page, or <http://127.0.0.1:8784/app> for the app. The first launch creates `data/signalops.sqlite3` and seeds a sample campaign of six fictional companies. **Settings → Reset demo** restores it.

To try live research without keys, open **New campaign**, choose **Use two example pages** and run it. SignalOps fetches those public pages and takes them through every stage.

Or run it with Docker:

```bash
docker build -t signalops .
docker run -p 8080:8080 -v signalops-data:/data signalops
```

## Configuration

Copy `.env.example` to `.env`. Every setting is optional.

| Variable | Purpose |
| --- | --- |
| `TAVILY_API_KEY` | Search, for discovery from filters and for news about each account |
| `OPENAI_API_KEY` | OpenAI-compatible key for company extraction and signal classification |
| `OPENAI_MODEL` | Model ID, `gpt-4o-mini` by default when a key is set |
| `OPENAI_BASE_URL` | OpenAI-compatible base URL, `https://api.openai.com/v1` by default |
| `SIGNALOPS_MONTHLY_BUDGET` | The most live research may cost in a UTC month, in dollars, by SignalOps's own estimate. No limit by default |
| `SIGNALOPS_PRICE_INPUT`, `SIGNALOPS_PRICE_OUTPUT` | Your model's price for a million tokens, in dollars. Known for `gpt-4o-mini`, assumed high for others |
| `SIGNALOPS_PRICE_SEARCH` | Dollars for one search credit, 0.008 by default |
| `SIGNALOPS_DB` | SQLite file location |
| `SIGNALOPS_SELLER_DIR` | Folder of extra seller profiles |
| `SIGNALOPS_WEBHOOK_URL` | HTTPS endpoint that receives approved drafts |
| `SIGNALOPS_WEBHOOK_SECRET` | Signs webhook payloads (`X-SignalOps-Signature: sha256=…`) |
| `HUBSPOT_TOKEN` | HubSpot private-app token: approved live drafts become notes on the matching company |
| `HUNTER_API_KEY` | Hunter key for the default workspace: contacts, and companies that match a campaign's filters. Other workspaces save their own |
| `SIGNALOPS_MONITOR_TICK` | Seconds between checks for due watched campaigns, email updates and data retention, 60 by default |
| `SIGNALOPS_SECRET_KEY` | Fernet key that encrypts each workspace's own webhook, HubSpot token and Hunter key, and companies' single sign-on secrets. Without it, only the variables above are used |
| `SIGNALOPS_ALLOW_PRIVATE_WEBHOOKS` | Set to `1` to let workspaces save webhooks on internal hosts, such as a self-hosted n8n. Off by default |
| `SIGNALOPS_ACCOUNTS` | Set to `1` to require sign-in. The next rows apply only then |
| `SIGNALOPS_BASE_URL` | The server's own https address, used in emailed links. Required |
| `SIGNALOPS_OWNER_EMAIL` | The first owner. Required unless sign-ups are open |
| `SIGNALOPS_SIGNUPS` | `invite` (default), `open`, or `company` to [run it as a service](#run-it-as-a-service-for-companies) |
| `SIGNALOPS_COMPANY_RUNS` | Live runs a month for a new company, 25 by default |
| `SIGNALOPS_SERVICE_DAILY_RUNS` | Live runs a UTC day for the whole server when companies register, 20 by default. `0` pauses live research |
| `SIGNALOPS_SUPPORT_EMAIL` | Where customers write. Shown on `/privacy` and `/security` too, also without accounts. Without it they name GitHub issues |
| `SIGNALOPS_TERMS_FILE` | With `company`: a text file with the terms to accept. Its first line names the version, such as `Version: 2027-01`; `# ` starts a heading and `- ` a list entry |
| `SIGNALOPS_HUNTER` | With `company`: set to `1` to let companies connect Hunter |
| `SIGNALOPS_SMTP_HOST`, `_PORT`, `_USER`, `_PASSWORD`, `_FROM` | Any SMTP service. The port is 587 by default, always with TLS. Host and From are required |
| `SIGNALOPS_EMAIL_CONSOLE` | Set to `1` on localhost to print emails instead of sending them |
| `SIGNALOPS_ACCOUNT_DAILY_RUNS` | Live runs a day for each customer when accounts and public mode are both on, 10 by default |

### Limit what live research spends

**Settings → Live research** shows how many live runs the open workspace has used this month, and lets an owner set the most it may use. A live run is one campaign run, retry, import or profile built from a website. Scheduled checks count too, and are skipped once the limit is reached. `0` pauses live research, and sample data is always free. This limit counts runs, not money. `SIGNALOPS_MONTHLY_BUDGET` limits the money for the whole server. Also set a spending limit with each provider.

### Send approved drafts to your stack

When `SIGNALOPS_WEBHOOK_URL` is set, every newly approved draft is posted as a `draft.approved` event. The event carries:

- the account: name, domain, score, priority and product
- the draft body
- its sources, with links and publication dates
- its line coverage

Slack incoming-webhook URLs get a formatted message. Any other URL, such as n8n, Zapier, Clay or your own service, gets JSON. Delivery happens after the approval response and retries once, and a failure never blocks an approval. **Settings → Integrations** shows the last delivery and can send a test event. Webhooks are turned off in public demo mode. [docs/integrations.md](docs/integrations.md) covers the payload, signature checks, and setup recipes for n8n, Clay, Zapier and Slack, with tested verifiers in `examples/webhook`.

### Send approved drafts to HubSpot

When `HUBSPOT_TOKEN` is set, every newly approved draft from **live research** is added to HubSpot. The company is found by domain, or created if it doesn't exist. The draft becomes a note on it, with the fit score, the strongest signal, line coverage and links to the cited sources. Each approved version is sent once, and **Send to HubSpot** in the Outreach Studio retries a failed sync. Demo accounts are fictional and are never sent. The token needs company read and write scopes. HubSpot is turned off in public demo mode. See [docs/integrations.md](docs/integrations.md#hubspot).

### One set of integrations per client

With `SIGNALOPS_SECRET_KEY` set, **Settings → Integrations** saves a webhook URL, a signing secret, a HubSpot token and a Hunter key for the open workspace. They are encrypted in the database, and the app never shows them again: Settings shows only the webhook's host, whether it is signed, and the last delivery.

- **The default workspace** uses its saved values and falls back to the variables above.
- **Client workspaces never fall back,** so client B's approvals can't reach the agency's own Slack or HubSpot by accident.

Create a key with:

```powershell
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Keep the key stable. If it changes, saved values can't be read: Settings asks you to enter them again, and nothing is sent until you do.

**Limits:**

- **Public addresses only.** A webhook saved in the app must reach a public https address on port 443, because without accounts anyone who can open the app could otherwise aim deliveries at internal services. `SIGNALOPS_ALLOW_PRIVATE_WEBHOOKS=1` lifts this.
- **The default workspace can't switch off the environment's values.** Clearing a saved value brings the environment variable back. To stop using one, unset the variable.

### Public demo mode

Set `SIGNALOPS_PUBLIC=1` to host a shared demo that strangers can use safely:

- **Spending limits:** live runs are limited to 3 per visitor and 30 for the whole site each UTC day (`SIGNALOPS_VISITOR_DAILY_RUNS`, `SIGNALOPS_SITE_DAILY_RUNS`). Building a profile from a website counts as a live run. A run is reserved atomically before the action starts and refunded if it fails, so parallel requests cannot exceed the limit. Offline demo runs are unlimited, but each visitor can create at most 20 campaigns a day (`SIGNALOPS_VISITOR_DAILY_CAMPAIGNS`). Over a limit, the API returns HTTP 429.
- **Concurrency:** each campaign runs one job at a time, and the site runs at most `SIGNALOPS_MAX_CONCURRENT_RUNS` jobs at once (3 by default).
- **Visitor identity:** visitors are identified by a salted SHA-256 hash of their IP address, never the address itself. `SIGNALOPS_HASH_SALT` is required. With `SIGNALOPS_TRUST_PROXY=1`, the IP comes from the rightmost `X-Forwarded-For` entry.
- **Privacy:** each visitor works in their own workspace. Only its creator can see, run or change a campaign, its accounts, drafts and exports. The sample campaign is shared, and visitors can't change its drafts.
- **Cleanup:** visitor campaigns are deleted after 24 hours, and a "Public demo" banner shows the live runs left today.
- **Allowed hosts:** set them with `SIGNALOPS_ALLOWED_HOSTS`.
- **With accounts on too:** visitors still get the demo, and people who sign in get workspaces that last. Their live runs count towards the site's daily limit. Integrations and live watches stay off for everyone.

## Deploying to Fly.io

`fly.toml` runs one small machine with a 1 GB volume for SQLite. The machine stops when idle and starts on the next request. The monitoring scheduler, which also sends email updates and applies data retention, runs inside the server, so it pauses with the machine. Watches that came due while it was stopped run once when it wakes, not once per missed interval. For checks on time, set `min_machines_running = 1`, which keeps one machine running and costs more.

```bash
fly launch --no-deploy --copy-config
fly volumes create signalops_data --size 1 --region iad
fly secrets set SIGNALOPS_HASH_SALT=$(openssl rand -hex 16) TAVILY_API_KEY=... OPENAI_API_KEY=...
fly deploy
fly certs add signalops.yourdomain.com   # then add a CNAME record: signalops -> <app>.fly.dev
```

Before you share the link, check that `/api/health` returns `ok` and that one live run completes.

**To run the service for companies instead of the demo,** follow [docs/going-live.md](docs/going-live.md). It uses `fly.service.toml`, which keeps the machine on so that research is not cut off.

**Releases:** a merge to `main` deploys to a staging app once CI passes, and a person promotes that same image to live. GitHub Actions and people use the same script:

```bash
python tools/release.py staging                     # deploy this commit to staging and wait until it is ready
python tools/release.py live --config fly.toml      # back up live, then promote staging's image as the public demo
python tools/release.py status                      # what runs where
```

`--config` has no default: `fly.toml` is the demo and `fly.service.toml` is the service for companies. The workflows need the secrets `FLY_STAGING_TOKEN` and `FLY_LIVE_TOKEN`. [docs/going-live.md](docs/going-live.md#releases) has the one-time setup and how to go back.

## Back up the database

```powershell
.\.venv\Scripts\python.exe -m signalops.backup                    # into data/backups, keeps the newest 7
.\.venv\Scripts\python.exe -m signalops.backup D:\backups --keep 30
```

It is safe while the app is running. Each copy is checked before older ones are removed, and only files it named itself are ever removed. To restore, stop the app, delete `signalops.sqlite3-wal` and `signalops.sqlite3-shm` beside the database, and put the backup in place of `signalops.sqlite3`. Saved integration tokens stay encrypted in the copy, so keep `SIGNALOPS_SECRET_KEY` too.

On Fly.io, `fly ssh console -C "python -m signalops.backup"` writes to the same volume as the database. Download the file with `fly ssh sftp get`, because a copy on the same volume doesn't protect against losing the volume.

## Design work

[docs/design/BRIEF.md](docs/design/BRIEF.md) describes the users, rules, screens and known weak spots. `python tools/design_capture.py` photographs every screen and state, on desktop and phone sizes, with sample data, into `artifacts/design-handoff`. It also fails if a page scrolls sideways or logs a script error.

## Development

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m playwright install chromium
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m mypy signalops
Get-ChildItem web/*.js | ForEach-Object { node --check $_.FullName }
```

CI runs the same checks and builds the Docker image on every push. It also runs the browser tests in Firefox and in WebKit, Safari's engine. To do that here, install one with `playwright install firefox` and set `SIGNALOPS_BROWSER=firefox`, or the same with `webkit`. WebKit is not Safari itself, and real phones are not tested. The browser tests start a temporary loopback server with isolated storage and block external traffic. See [ARCHITECTURE.md](ARCHITECTURE.md) for the design.

## Limits

- **Sources:** live research sees only accessible public pages. It can miss pages rendered with JavaScript or blocked to crawlers, and public claims may be outdated. Job boards other than Greenhouse, Lever and Ashby are not read, and only Ashby says when a role was published.
- **Contacts:** they are only as good as Hunter's data, and a person may have left. Hunter and the job boards were built against their published documentation and tested with simulated answers, not yet with live accounts.
- **Score:** the fit score orders accounts for research. It is not a validated predictor of purchase.
- **Draft checks:** rule-based checks can flag valid edits and miss unsupported prose. Read the sources before you send anything.
- **Generated profiles:** a profile reflects only what the website says, and it can only use the fifteen known signal types. Review it before running a campaign.
- **Not built yet:** Google sign-in for everyone, SAML, SCIM, billing, and sending. Sending is deliberately left to your sequencer.

SignalOps AI is an independent project by Sabarish Raja. It is not affiliated with Kong or any vendor in its profiles.
