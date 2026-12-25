# SignalOps as a service: plan

Spec: `docs/superpowers/specs/2026-12-25-company-service-design.md`. Tests come first in each step.

- [x] 1. Companies and registration: tables, `SIGNALOPS_SIGNUPS=company`, `/register`, operator email.
- [x] 2. Isolation: own profiles only, no sample data, new workspaces join the company.
- [x] 3. Limits: monthly runs for each company, run queue, webhook check at delivery.
- [x] 4. Operator console: list, detail, limit, suspend.
- [x] 5. Setup: product form, who to research, start.
- [x] 6. Front page for the service, and the pages about security and privacy.
- [x] 7. README, ARCHITECTURE, `.env.example`, full test run, screenshots.
