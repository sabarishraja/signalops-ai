# Switching the hosted site from demo to service

Date: 2026-12-25.

- **Preflight:** `python -m signalops.check` reads the same settings as the server and says in plain words what would stop
  customers: settings the server refuses, a missing encryption key, a host that is not allowed, a mail server that does not
  accept the login. `--send-test` also emails the operator. It never prints a secret, and it changes nothing.
- **A second Fly config,** `fly.service.toml`, for the same app and volume. The demo config stops the machine when nobody
  browses, which would end research that is running, so this one keeps a machine on. `fly.toml` stays the way back.
- **Demo visitors' work** is deleted a day after it was made, also when the server now runs as a service. A visitor's
  workspace has no row in `workspaces`, so nobody else's work can match.
- **The guide** is `docs/going-live.md`: the order of steps, how to check each one, and how to go back.
