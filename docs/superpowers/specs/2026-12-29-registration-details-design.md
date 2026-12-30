# Registration details: a company and the person responsible for it

Date: 2026-12-29. Status: requested by the owner ("me as the responsible person for the company. When registering for this
service, I want to add all the details"). Extends `2026-12-25-company-service-design.md`.

## Why

A registration held a company name, a website and an address. The operator could not see what kind of company it was, or who
answers for its account.

## Decisions

- **The form has two groups,** all required. *Your company:* name, website, industry, size (1-10, 11-50, 51-200, 201-1000,
  1001+) and country. *Responsible person:* full name, job title and work email. Then a box to tick: "I am allowed to
  register this company and am responsible for its account." No phone number: nothing uses it.
- **`RegisterInput` keeps the new fields optional, and the route requires them.** The same record is stored while the link
  waits, so registrations made before this change still complete. They get no details, because nobody confirmed anything.
- **A new table, `company_details`,** one JSON row for each company. The previous release inserts into `companies` by
  position, so a new column there would break a rollback. A company without a row is normal everywhere.
- **The responsible person is linked to an account.** The record keeps their account id beside the name and title. An owner
  can hand the role to another owner of the company's first workspace, not to a name without an account. That link is what
  lets a deleted account take its name and title with it.
- **Deleting an account clears them** wherever that person is named, also in a company they left earlier. The same check runs
  at startup, for accounts deleted by the previous release after a rollback. Closing the company deletes the row. A
  registration still waiting for its link is deleted with the account too.
- **The confirmation is about registering.** Its time stays when the role passes to someone else, and the screens call it
  "Registration confirmed".
- **Who:** owners of the first workspace change the details in Settings. Others in that workspace read them. People
  invited only to a side workspace do not: they may be the company's own customers. The audit
  log of the first workspace says which parts changed, never the values.
- **The operator sees them** on the company's page in the console. This is account information, not the company's work. The
  privacy page says so.
- **The download** of the first workspace includes them.

## Routes

    POST /api/auth/register                       industry, size, country, name, job_title, confirmed are new
    GET  /api/workspaces/{workspace_id}/company   anyone in the workspace; `editable` says whether they may change it
    PUT  /api/workspaces/{workspace_id}/company   an owner of the company's first workspace

Both answer 404 where companies do not register, and for a workspace the caller is not in.

## Limits

- Nobody checks that the details are true. The operator can compare the email domain with the website, as before.
- After a rollback, a link sent by this release and not yet used fails in the previous one, which refuses fields it does not
  know. That person registers again. Companies that already exist are not affected.
