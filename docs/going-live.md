# Going live: from public demo to a service for companies

This replaces the demo at the same address. The database is kept. Allow time for DNS changes, which can take a few hours.

## Before you start

You need an email provider, such as Resend or Postmark, with your sending domain verified. The provider lists the DNS records to add where you manage your domain. Without email, nobody can register or sign in.

Decide these too: your terms, your price and an address customers can write to. Read `/privacy` and `/security` once more and make sure you agree with every line.

## 1. Save the secrets

Run this in your own terminal. Never paste the values into a chat or a file in this repository.

```bash
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"   # the encryption key
fly secrets set --stage --app signalops \
  SIGNALOPS_OWNER_EMAIL=you@yourdomain.com \
  SIGNALOPS_SUPPORT_EMAIL=help@yourdomain.com \
  SIGNALOPS_SECRET_KEY=... \
  SIGNALOPS_SMTP_HOST=... SIGNALOPS_SMTP_USER=... SIGNALOPS_SMTP_PASSWORD=... \
  "SIGNALOPS_SMTP_FROM=SignalOps <hello@yourdomain.com>"
```

`--stage` saves them without restarting the demo. Keep a copy of `SIGNALOPS_SECRET_KEY` in a password manager: without it, saved tokens cannot be read again.

`SIGNALOPS_OWNER_EMAIL` is the operator. Only that address opens the **Companies** console.

## 2. Back up

```bash
fly ssh console --app signalops -C "python -m signalops.backup"
fly ssh sftp get /data/backups/<name it printed> --app signalops
```

## 3. Switch

```bash
fly deploy --config fly.service.toml
fly ssh console --app signalops -C "python -m signalops.check --send-test"
```

The check must end with **Ready** and the test email must arrive, not in spam. This setup keeps one machine running all the time, which costs more than the demo's sleeping one: a machine that stops when nobody browses would cut off research.

If the repository has a `FLY_API_TOKEN` secret, change `flyctl deploy` in `.github/workflows/deploy.yml` to use `--config fly.service.toml` first. Otherwise the next merge brings the demo back.

## 4. Try it as a customer

1. Sign in at `/signin` with the operator's address. You land on **Companies**.
2. In a private window, register a test company with another address of yours.
3. Describe a product, paste two page links and start research. Drafts should reach the review queue.
4. In the console, suspend the test company and check that it is locked out. Then reactivate it.

## 5. Add search and a model, when you are ready

Set a spending limit at each provider first. Then set `TAVILY_API_KEY`, and `OPENAI_API_KEY` with `OPENAI_MODEL`. Start with a low `SIGNALOPS_SERVICE_DAILY_RUNS`, such as 20, which caps all companies together.

## Going back

`fly deploy` without `--config` brings the demo back. It needs `SIGNALOPS_HASH_SALT`, which is still set. Companies' work stays in the database, but they cannot sign in while the demo runs. Tell them first, and suspend them in the console, because their weekly checks would otherwise keep running and using credits.
