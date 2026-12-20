# "Run it on your company": seller profile from a website

Status: designed and built autonomously while the owner was away (2026-12-19). Every call below marked **(Claude's call)** is open for the owner's review.

## Why

Vendors and CEOs are part of the audience. The strongest pitch to them is their own products, real accounts and sourced drafts, not a sample built for someone else. Today a seller profile is a hand-written JSON file. This feature builds one from a company's public website in about a minute, and the visitor reviews it before anything runs.

## What the visitor does

1. Opens **Your company** in the dashboard, or follows "try it on your company" from the front page.
2. Enters a website, for example `acme.com`.
3. SignalOps reads up to four public pages: the home page plus up to three product, platform, solution or feature pages linked from it. The model then drafts a seller profile:
   - products, each with its description, problem, value, discovery question and disqualifier
   - two buyer roles per product
   - the signal types each product fits
4. The visitor sees the profile. **Each product shows the page it came from**, which is the product's own "every line traces to a source" moment.
5. "Find accounts for this profile" opens the usual campaign form with this profile selected and live mode on.

## Goals

- A profile that is **grounded**. Products must come from the fetched pages, and a product whose name does not appear on its source page is dropped.
- **Safe with untrusted pages.** Page text is data, never instructions. Search queries come from fixed templates, never from model-written strings. Only categories from the fixed list of ten are kept.
- **Bounded cost.** One model call per profile. In public mode a profile counts as one live run against the visitor's and the site's daily limits, charged only on success.

## Non-goals

- Editing the generated profile in the UI. The visitor can regenerate, or write a JSON profile.
- New signal types. The ten existing types are about technical infrastructure (AI, APIs, platforms, cloud).
- Profiles without a model. Writing products and personas from prose needs one.

## Anti-goals

- Inventing products, customers or claims the site does not make.
- Letting a page's text steer the model, the search queries or other visitors' data.

## Approaches considered

1. **Synchronous endpoint, profile stored in SQLite (chosen, Claude's call).** `POST /api/sellers/generate` fetches pages, calls the model, validates and stores the result. It takes about 10–40 seconds, during which the UI shows progress. This is the simplest choice and reuses the safe fetcher and the model client.
2. **As a background run with stages,** like campaigns. It is more resilient, but it doubles the workflow surface for a one-minute task. Rejected for now.
3. **Generate in the browser** from pasted text. No fetching, but there's no grounding to real pages, and it is clumsy for the visitor. Rejected.

## Decisions (all Claude's calls)

- **Storage.** A `seller_profiles` table holds `(id, owner, payload, created_at)`.
  - Ids look like `site-<domain-slug>-<4 hex>`.
  - In public mode only the visitor who created a profile sees and uses it.
  - The hourly cleanup deletes generated profiles older than 24 hours, like campaigns.
- **Profile fields.** `SellerProfile` gains `origin: str | None`, for example "Generated from 4 public pages of acme.com". `Product.url` is always the page the product was found on, which serves as the trace.
- **Fixed parts** (not written by the model):
  - `exclude_domains` is the seller's own domain.
  - `discovery_queries` come from five fixed templates using `{who}{where}{topics}`, filled with the model's `discovery_topics` (capped at 80 characters).
- **Model output validation:**
  - 1–4 products and 1–3 personas each
  - text fields capped
  - categories filtered to the ten known keys, and a product with none left is dropped
  - a product's source index must be valid, and its name must appear in that page's text (case-insensitive)
  - if no product survives, the request fails with a clear message
- **No model configured:** the endpoint returns 503, and the page explains that it needs `OPENAI_API_KEY`. It shows the fictional Lumen profile so the visitor can see what a profile looks like.
- **Wrong fit:** when the site's products map poorly to the ten signal types, the review screen says which signal types it will look for, so a poor fit is visible before any run.
- **Front page:** a quiet "or try it on your company" link under the hero buttons. The main button stays "Open the live demo" until live keys are on the server.

## Left to the builder

- Which links count as product pages. Choose same-site links whose path mentions product, platform, solution, feature, use case or pricing, keeping the first three, deduplicated.
- The prompt wording.
- The UI layout, within the existing dashboard design system.
