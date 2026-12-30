# Going live: from public demo to a service for companies

This replaces the demo at the same address. The database is kept. Allow time for DNS changes, which can take a few hours.

## Before you start

You need an email provider, such as Resend or Postmark, with your sending domain verified. The provider lists the DNS records to add where you manage your domain. Without email, nobody can register or sign in.

Staging must exist and run the commit you want to switch to. See [Releases](#releases) below.

Decide these too: your terms, your price and an address customers can write to. Read `/privacy` and `/security` once more and make sure you agree with every line.

## Set up email with Gmail, for a pilot

This needs no domain and changes no DNS. Gmail allows about 500 emails a day. Customers see a Gmail address, so move to a provider with your own domain before the service grows.

1. Make a new Google account only for SignalOps. If its password leaks, your own mail is not affected.
2. Turn on 2-Step Verification for it. Then make an app password at <https://myaccount.google.com/apppasswords>.
3. In your own terminal, run `python tools/email_setup.py you@example.com --gmail new.account@gmail.com --save signalops`.
4. Replies arrive in that inbox, so it can also be `SIGNALOPS_SUPPORT_EMAIL`.

## Set up email with Resend

The free plan sends 100 emails a day and 3,000 a month (checked December 30, 2026).

1. **Check email forwarding at Namecheap first.** Under **Domain List > Manage**, look at the domain's email forwarding. Resend needs **Custom MX**, which turns Namecheap's forwarding off for the whole domain. If any address there forwards mail you need, stop, and use a separate domain for SignalOps email.
2. In Resend, choose **Domains > Add Domain**. Enter `signalops.sabarishraja.com` and pick North Virginia, the region nearest the server. Leave open and click tracking off.
3. At Namecheap, open **Advanced DNS** and add what Resend's **Records** tab shows. Copy the values from there. Host leaves out `.sabarishraja.com`:

   | Type | Host | Value |
   | --- | --- | --- |
   | MX, under **Mail Settings > Custom MX** | `send.signalops` | The mail server Resend shows, priority 10 |
   | TXT | `send.signalops` | The one starting with `v=spf1` |
   | TXT | `resend._domainkey.signalops` | The long key |
   | TXT | `_dmarc.signalops` | `v=DMARC1; p=none;` |

   Leave the `signalops` record that points at the site alone.
4. In Resend, choose **Verify DNS Records**. It often takes 15 minutes, and can take up to 72 hours.
5. Choose **API Keys > Create API Key**. Pick **Sending access** and only this domain. Resend shows the key once.
6. In your own terminal, run `python tools/email_setup.py you@example.com --save signalops`. It asks for the key, sends you a test email, and saves the settings once you say it arrived.

This address only sends. Replies to it reach nobody, so set `SIGNALOPS_SUPPORT_EMAIL` to an inbox you read.

## 1. Save the secrets

Run this in your own terminal. Never paste the values into a chat or a file in this repository.

```bash
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"   # the encryption key
fly secrets set --stage --app signalops \
  SIGNALOPS_OWNER_EMAIL=you@yourdomain.com \
  SIGNALOPS_SUPPORT_EMAIL=help@yourdomain.com \
  SIGNALOPS_SECRET_KEY=...
```

With another provider than Resend, also set `SIGNALOPS_SMTP_HOST`, `SIGNALOPS_SMTP_USER`, `SIGNALOPS_SMTP_PASSWORD` and `SIGNALOPS_SMTP_FROM`.

`--stage` saves them without restarting the demo. Keep a copy of `SIGNALOPS_SECRET_KEY` in a password manager: without it, saved tokens cannot be read again.

`SIGNALOPS_OWNER_EMAIL` is the operator. Only that address opens the **Companies** console.

### Your terms

Have a lawyer approve them, and name the business that signs. Save them as a text file whose first line is a version, such as `Version: 2027-01`. Lines that start with `# ` become headings and those with `- ` a list. Put the file on the server's volume and name it:

```bash
MSYS_NO_PATHCONV=1 fly ssh sftp put terms.txt /data/terms.txt --app signalops
fly secrets set --stage --app signalops SIGNALOPS_TERMS_FILE=/data/terms.txt
```

The server does not start if it cannot read the file. Companies accept that version when they register. When the text changes, change the version too, and restart.

## 2. Switch

On an up-to-date `main` with nothing uncommitted:

```bash
python tools/release.py live --config fly.service.toml
fly ssh console --app signalops -C "python -m signalops.check --send-test"
```

The script backs up the live database, downloads the copy to `data/backups/` and checks it before it changes anything. It ends by printing the command that goes back.

The check also asks the AI provider whether it accepts the key, which is free. It must end with **Ready** and the test email must arrive, not in spam. This setup keeps one machine running all the time, which costs more than the demo's sleeping one: a machine that stops when nobody browses would cut off research.

From now on, choose `fly.service.toml` at every release. Choosing `fly.toml` brings the demo back.

## 3. Try it as a customer

1. Sign in at `/signin` with the operator's address. You land on **Companies**.
2. In a private window, register a test company with another address of yours.
3. Describe a product, paste two page links and start research. Drafts should reach the review queue.
4. In the console, suspend the test company and check that it is locked out. Then reactivate it.

## 4. Add search and a model, when you are ready

Set a spending limit at each provider first. Then set `TAVILY_API_KEY`, and `OPENAI_API_KEY` with `OPENAI_MODEL`.

`fly.service.toml` lets all companies together start 20 live runs a day and spend about $100 a month. Change `SIGNALOPS_SERVICE_DAILY_RUNS` and `SIGNALOPS_MONTHLY_BUDGET` there. For a model other than `gpt-4o-mini`, also set `SIGNALOPS_PRICE_INPUT` and `SIGNALOPS_PRICE_OUTPUT`, or a high price is assumed. After a few days, compare the estimate on **Companies** with the providers' own bills.

Hunter stays off until it agrees in writing. Then set `SIGNALOPS_HUNTER=1`.

## Going back

`python tools/release.py live --config fly.toml` brings the demo back. It needs `SIGNALOPS_HASH_SALT`, which is still set. Companies' work stays in the database, but they cannot sign in while the demo runs. Tell them first, and suspend them in the console, because their weekly checks would otherwise keep running and using credits.

# Releases

A merge to `main` goes to staging. A person then promotes that same image to live. Nothing reaches live on its own.

| Command | What it does |
| --- | --- |
| `python tools/release.py staging` | Builds the current commit, deploys it to staging and waits until `/api/ready` says it is ready. |
| `python tools/release.py live --config fly.toml` | Promotes staging's image to live as the public demo. |
| `python tools/release.py live --config fly.service.toml` | Promotes staging's image to live as the service for companies. |
| `python tools/release.py status` | Shows what runs where. Changes nothing. |

`live` refuses unless staging is ready and runs the latest commit on `main`, and your checkout is that commit. It then wakes live, backs up its database, downloads and checks the copy, deploys, and waits until live is healthy on the new image. The first failure stops the rest. You must always say which mode live gets, because the wrong one would replace the service with the demo.

If the release goes wrong, run the command it printed. It puts back the previous image and mode, not the database. Go back one release only: an older one may not start with today's data. To go further, restore the copy made before that release (`docs/backups.md`). Do it soon: Fly may delete an image that no machine uses. For the same reason, never destroy the `signalops-staging` app while live runs an image built there.

## Create staging, once

Staging has its own volume and keys, and never holds customer data. It must be in the same Fly organization as live, because Fly shares images only within one. It runs all the time, so it adds the cost of a second small machine.

Run these in Git Bash, on a commit that has `/api/ready`:

```bash
fly apps create signalops-staging --org personal
fly volumes create signalops_staging_data --app signalops-staging --region iad --size 1 --yes
fly secrets set --stage --app signalops-staging SIGNALOPS_HASH_SALT=$(openssl rand -hex 16)
python tools/release.py staging
```

Use a new salt, not live's. Without one, the app does not start.

## Let GitHub do it, once

1. Create a token for staging alone: `fly tokens create deploy --app signalops-staging --expiry 8760h`. In the repository's **Settings > Secrets and variables > Actions**, save it as `FLY_STAGING_TOKEN`. Copy the whole value, including `FlyV1 ` at the start.
2. In **Settings > Environments**, create `live`. Add yourself as a required reviewer, and allow only the `main` branch.
3. Create a token for live: `fly tokens create org --org personal --expiry 8760h`. Save it as `FLY_LIVE_TOKEN` in the `live` environment, **not** as a repository secret. It has to read staging and deploy live, and a deploy token covers only one app. This one can change every app in the organization.
4. Delete the old `FLY_API_TOKEN` secret if there is one.

The tokens expire after a year, so replace them before then. With both saved, merges to `main` deploy to staging by themselves, and **Actions > Promote to live > Run workflow** promotes. Pick the mode there: the first choice in the list is refused on purpose.

A copy downloaded by GitHub goes away when the job ends, because customer data must not be kept there. The copy on live's own volume stays. Run the script on your own computer when you want a copy in `data/backups/`.

## Copy the live database by hand

The demo sleeps when idle, so open `https://signalops.sabarishraja.com/api/health` first and wait for the answer.

```bash
fly ssh console --app signalops -C "python -m signalops.backup"
MSYS_NO_PATHCONV=1 fly ssh sftp get /data/backups/<name it printed> --app signalops
```

`MSYS_NO_PATHCONV=1` is for Git Bash on Windows, which otherwise rewrites `/data/...` into a Windows path. Leave it out in PowerShell. The release script does not need it.
