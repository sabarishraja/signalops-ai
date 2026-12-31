# Closing a company, and contract dates

Phase 2 of the [enterprise plan](2026-12-29-enterprise-plan.md) lists "close company" and "contract fields" as needed before the first payment. Its exit test: "a closed test company is gone from the live database". The owner approved the plan and asked to keep building.

## Why

- **Leaving:** today only the last person in a company can remove it, by deleting their own account. A company with a team cannot leave. Buyers check this before they sign.
- **Renewing:** nothing records what a company bought or when that ends.

## Closing a company

- **Who:** an owner of the company's first workspace, who types the company's name. API keys cannot. The operator can too, for a customer who asks by email or is suspended.
- **Seven days first.** The company keeps working, everyone in it sees the date, its owners and the operator get an email, and it can be kept. A closing the operator scheduled can only be undone by the operator.
- **Download first:** one file with every workspace of the company, in the shape of the existing workspace download. Saved tokens are left out.
- **Then it is deleted:** the workspaces and all under them, the company, its details, terms, contract, sign-in settings, and the accounts of people who are in no other workspace. Queued research is cancelled; the deletion waits for a running stage. The database file is then rebuilt, so deleted text is not left in its free space. Owners and the operator get a last email.
- **What stays:** salted hashes of the website and addresses that stop a new free allowance this month and remember a suspension for a year (as today), the cost of its research without a name, and backups for up to 30 days. Whoever restores a backup deletes the company again: `docs/backups.md`.

## Contract

- The operator records plan, first day, last day and invoice reference in the console. The company's owners see them in Settings, and its log shows the change.
- The operator gets an email 60, 30 and 7 days before the last day, and on it. Dates that are already closer when entered send only the later ones.
- **Nothing stops by itself on the last day.** Cutting off a customer is a person's decision.
- No prices and no payment: invoices are made by hand (decision 6 is open).

## Approaches

| Option | Verdict |
| --- | --- |
| Delete at once | Rejected: one mistake, or one stolen session, destroys a team's work |
| Mark as closed and keep the rows | Rejected: it is not deletion |
| **Wait seven days, then delete** | Chosen |

## Parts

- `store.py`: schema version 3 adds `closings` and `company_contracts`, both removed with their company. New tables only, so the release before can still open the database.
- `closing.py`: what is due, and the words of the emails. Runs in the upkeep loop.
- `company_routes.py`: close, keep and download, for owners. `operator_routes.py`: the same for the operator, and the contract.
- `web/company.js` stays about products; the new panels are in `web/closing.js`.
