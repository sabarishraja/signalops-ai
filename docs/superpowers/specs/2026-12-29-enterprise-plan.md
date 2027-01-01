# SignalOps enterprise plan

Date: 2026-12-29. Status: draft for the owner to approve. Once approved, it replaces the order of work in `2026-12-25-product-plan.md`.

## Approach

| Option | For | Against |
| --- | --- | --- |
| **A. Design partners on today's architecture (recommended)** | Already built; fixed cost under $20 a month | One server: short outages, manual support |
| B. Rebuild for scale first | Fewer moves later | Solves load nobody has |
| C. Enterprise paperwork first (SOC 2, SAML) | Opens large buyers | Five-figure cost with no buyer asking |

The largest unknown is whether anyone will pay, not whether the server copes. **Not worth doing yet:** Kubernetes, microservices, a frontend framework, a message broker, SOC 2.

## 1. The product

SignalOps researches companies from public pages, finds a reason to write now, and drafts the message. A person approves every draft.

- **Buyers:** first, small sales agencies and founders who sell. Later, mid-size sales teams, who need single sign-on, a CRM and security answers.
- **Different because:** each line shows what backs it, code checks quotes, and we publish weak accuracy numbers too.
- **Will not:** send email, read LinkedIn, sell contact data, approve in bulk, or let agents choose their own next step.

## 2. The customer journey

"Works" means built and tested. The live site is still the demo, so no customer can use it yet.

| Step | State | What the code shows |
| --- | --- | --- |
| Landing page | Partly | Company version shows only in service mode; being rebuilt |
| Register | Partly | Needs email; company details being added |
| Accept terms | Missing | No terms, no record of acceptance |
| Sign in | Partly | Emailed links need a provider; single sign-on tested only with a simulated one |
| Describe product, choose targets | Works | Two-step setup |
| First research | Partly | Without keys: pasted links and template drafts |
| Review and approve | Works | Line labels, feedback, writing rules |
| Invite the team | Works | Three roles, audit log |
| Use the result | Works | CSV, webhook, HubSpot. No Salesforce |
| Weekly monitoring | Works | Needs the always-on service setup |
| See the value | Partly | Counts approvals and marks, not replies or meetings |
| Get help | Partly | Support address only after sign-in; privacy questions go to public GitHub issues |
| Pay | Missing | Only a run limit, set by hand |
| Renew | Works | Contract dates and email reminders to the operator (2026-12-31) |
| Leave | Works | One download, then deletion after seven days (2026-12-31) |

## 3. Design

| Screen | Purpose |
| --- | --- |
| Overview | What needs me today |
| Review queue, Outreach Studio | Decide and edit |
| Campaigns, Accounts, Buying signals, Monitoring | What was researched, found and changed |
| Your company, Agents, Agent activity | What we sell, who works, what they did |
| Team, Audit log, Settings | Control |
| Companies | The operator's console |

**Simplify:** the menu has 13 items. Aim for six: Overview, Review, Campaigns, Accounts, Agents, Settings. Ask partners first. Signals and Monitoring join Accounts; Studio joins Review; Activity joins Agents; the rest joins Settings.

**Accessibility:** WCAG 2.2 level AA. Labels, focus outlines and a skip link exist, but no automated check. Add one, and test register, setup and review by keyboard and screen reader.

## 4. Features

| Must have before the first paying company | Why |
| --- | --- |
| Email, search and model keys, with limits | Registration and real research need them |
| Terms and data agreement, with acceptance recorded | No contract otherwise |
| Private support, privacy and security addresses | Personal data must stay out of public issues |
| Close company, with full export and deletion | A promise buyers check |
| Plan, contract dates and invoice reference in the console | Renewals; invoice by hand at first |
| Off-site backups and alerts | Lost work loses the customer |

| Needed for enterprises | Why |
| --- | --- |
| Single sign-on proven with Okta, Entra ID and Google | Built but unproven |
| SCIM, and domain proof by DNS | Automatic removal; fewer manual checks |
| Salesforce; replies and meetings from the CRM | Shows results |
| Penetration test, then SOC 2 | Procurement |

**Later, when a customer asks:** SAML, more sources, a public API, a Chrome extension, other languages.

## 5. Architecture

```
Now:     browser -> one FastAPI process (web + run threads + scheduler) -> SQLite on one volume
Target:  browser -> web x2 --+
                             +-> Postgres (data + run queue) -> backups
         workers xN ---------+-> search, model, CRM
         Workflow stays the only orchestrator.
```

**Stays:** FastAPI, plain JavaScript, the fixed workflow, the workspace scope.

| Move | Trigger |
| --- | --- |
| Object storage | Now, for backups, which share the database's disk. For files, when we store uploads |
| Numbered schema migrations | Now: models refuse unknown fields, so an older release may fail on newer rows |
| Worker process on the same machine | Page p95 over 1 s during runs for a week, or 5 runs a month cut off by deploys |
| Postgres | A contract promises 99.9%, a second machine is needed, write waits exceed 250 ms p95 for a week, or data passes 5 GB |
| Workers on their own machines | After Postgres (a Fly volume serves one machine), when queue wait passes 30 min p95 |
| Separate queue product | Postgres queue cannot keep up in a load test |
| Key per customer; EU region | A signed contract requires it |

Nothing measures these times today, so start there. All SQL sits in `store.py`, but ten other modules import SQLite, so Postgres is more than a one-file change.

## 6. Infrastructure

| Concern | Today | Plan |
| --- | --- | --- |
| Environments | Local, live | Add staging: own Fly app, volume and keys, never customer data |
| Deploys | By hand. `deploy.yml` would redeploy the *demo* | Merge deploys staging; a person promotes the same image. Fix that first |
| Rollback | Previous image | Also back up before each deploy; keep data readable by the previous release |
| Backups | Manual command; Fly's daily snapshots | Daily encrypted off-site copy, kept 30 days; monthly restore drill with test data |
| Monitoring | Health check that never touches the database | Check database, disk and scheduler; outside uptime check; error reports without customer text |
| Alerts | None | Down 10 min, backup missed, 80% of daily runs, email failing |
| Secrets | Fly secrets, one encryption key | Copy in a password manager; build key rotation |

**Rough monthly cost (USD, prices checked 2026-12-29)**

| Stage | Fixed | Use |
| --- | --- | --- |
| Demo today | Under $4 | $0 |
| 3 to 5 partners: live and staging machines, free email, storage and monitoring tiers | About $8 | About $9 a company, $25 at worst |
| About 20 companies: 1 GB machine, paid email, errors and support | About $90 | About $180 |
| Enterprise: four 1 GB machines, Postgres | About $155, plus audits | By contract |

Use assumes 25 runs of 12 accounts per company: about $0.35 a run (36 search credits, plus an estimated $0.06 for a small model), $1 at worst. These are estimates from the code's limits, before retries.

Sources: [Fly](https://docs.fly.io/about/pricing) (512 MB $3.69, 1 GB $6.70, volume $0.15/GB), [Fly Postgres](https://docs.fly.io/mpg) (from $38 plus $0.28/GB), [Fly support](https://fly.io/pricing?goal=compare-plan-prices&need=compare-standard-premium-and) ($29), [Resend](https://resend.com/pricing) (free to 100 a day, then $20), [Tavily](https://docs.tavily.com/documentation/api-credits) ($0.008 a credit), [OpenAI](https://developers.openai.com/api/docs/pricing), [Sentry](https://sentry.io/pricing/) (free, then $29), [UptimeRobot](https://uptimerobot.com/pricing/) (free), [Tigris](https://www.tigrisdata.com/pricing/) (5 GB free).

## 7. Security, privacy and legal

- **Isolation:** one scope for every request; other customers' records answer 404. The sign-in test walks every route, but the cross-workspace test uses a hand-picked list. Make it walk every route too.
- **SOC 2:** we have none, and say so. It takes policies, evidence, an auditor and usually 3 to 12 months of observation (Type 2). [Vanta](https://www.vanta.com/collection/soc-2/soc-2-audit-cost), which sells this, puts the first at $10,000 to $80,000 or more. Start when a signed deal depends on it. Until then: a security page, a questionnaire and a penetration test.
- **Data agreement:** the customer decides whom to research; SignalOps processes for them. List Fly, Tavily, OpenAI and the email provider as subprocessors. Hosting is in the US, so EU customers need transfer terms.
- **Contacts:** personal data. Keep today's rules: found only on request, source kept, do-not-contact list. Add a way for those people to reach us. EU guidance on [web scraping for AI](https://www.edpb.europa.eu/public-consultations/guidelines-032026-on-web-scraping-in-the-context-of-generative-ai_en) finished consultation in October; watch for the final text.
- **Provider terms:** [Hunter](https://hunter.io/terms-of-service) section 8 forbids building "a similar or competitive service" without written consent. Customers bring their own keys, which may not settle it. Keep Hunter off for customers until it answers; that needs a small switch. [Tavily](https://www.tavily.com/terms) allows use inside customer applications but forbids resale and competing products: ask it to confirm our use.

## 8. Quality

- **Evals:** holdout precision is 81% and recall 74%, rules only. Measure the model too, and grow the holdout with partners' consented examples.
- **Tests:** about 700 today. Add isolation, accessibility, restore, and an approved staging run with real keys.
- **Cost control:** runs are capped, money is not. The default of 100 runs a day could cost about $100 a day. Start at 20. Limit the length of Writer and Fact-checker answers, and price the tokens and searches each step already counts.
- **Targets:** 99.5% monthly uptime; pages under 1 s p95; 95% of runs done in 30 minutes; restored within 4 hours, losing at most 24 hours of work. Promise nothing until measured for three months.

## 9. Phases

| Phase | Goal and work | Exit test | Only the owner |
| --- | --- | --- | --- |
| **0. Safe to switch on** | Merge both builds; staging; off-site backup; alerts; deploy fix; numbered migrations | Staging restored from its own last nightly copy; stopping it sends an alert within 15 minutes | Approve this plan; accounts at providers |
| **1. Design partners** | Service mode, keys, private support address, metrics, short pilot terms and data agreement | Three outside companies each approve 10 drafts and return in week 4 | Find partners; domain, keys and limits; contracting party; ask Hunter and Tavily |
| **2. First payment** | Full terms, close company, contract fields, money cap, simpler menu | One invoice paid; a closed test company is gone from the live database | Lawyer; price |
| **3. Enterprise ready** | Real single sign-on, SCIM, Salesforce, penetration test, questionnaire; Postgres if triggered | One enterprise passes its security review and signs | Lead sales; approve test and SOC 2 spending |
| **4. Scale** | Triggered moves only; self-serve billing | Two machines, one stopped, no customer notices; first renewal signed | Hire support; set budget |

If phase 1 fails its test, change the product, not the infrastructure.

## 10. Decisions for the owner

| # | Decision | Recommendation | What it changes |
| --- | --- | --- | --- |
| 1 | Approach, and who the first three partners are | A; two agencies and one founder | Everything after phase 0 |
| 2 | Product domain and email provider | A domain of its own, after a name check; Resend, free tier | Registration cannot work without it |
| 3 | Provider keys and the most to spend | Yes; $100 a month in total, 20 runs a day | Real research, or templates only |
| 4 | Who signs contracts, and whether code stays public | A registered business; a lawyer for terms; make the repository private before the first payment | Payment, liability, copying (no licence today); the security page's "code is public" line |
| 5 | Where the demo lives | A separate small app: the code refuses to run both together | The landing page's demo link |
| 6 | Pricing | Decide after partners' week 4, from measured cost and use | Billing work, plan limits |

## Not confirmed

- The real cost of a run, and whether each provider's spending limit stops use or only warns.
- Hunter and single sign-on against the real services.
- How long Fly Postgres keeps backups.
- Whether the name is free to use as a trademark.
- Legal points are a reading of public pages, not legal advice.
