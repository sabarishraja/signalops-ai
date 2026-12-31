# Backups

Every night SignalOps copies its database, encrypts the copy on its own server, and uploads it to separate storage. Copies are kept for 30 days, and the newest one is never deleted. Without this, losing the server's disk could lose everything.

The commands use the live app, `signalops`. For staging, use `--app signalops-staging`.

## Turn it on

Do this once for each app. Staging and live each need their own storage and their own key.

1. Create the storage. Do not add `--public`.

   ```bash
   fly storage create --app signalops
   ```

   Fly saves the address and password of the storage on the app, and prints them once. **Copy them to your password manager now.** Fly cannot show them again.

2. Create the encryption key, and save it in your password manager too:

   ```bash
   python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
   ```

3. Give the key to the app. This restarts it.

   ```bash
   fly secrets set --app signalops SIGNALOPS_BACKUP_KEY=...
   ```

4. Make the first copy, and check that it can be restored:

   ```bash
   fly ssh console --app signalops -C "python -m signalops.offsite push"
   fly ssh console --app signalops -C "python -m signalops.offsite drill"
   ```

From then on, a copy is made soon after midnight UTC. If that fails, it is tried again every hour. A server that sleeps when nobody visits makes its copy when it next wakes up.

## Keep the key safe

**Without `SIGNALOPS_BACKUP_KEY` the copies cannot be opened, by anyone.** Keep these in a password manager, not only on Fly:

- `SIGNALOPS_BACKUP_KEY`, which opens the copies.
- `SIGNALOPS_SECRET_KEY`, which opens the customer tokens inside the database.
- The storage values from step 1: `BUCKET_NAME`, `AWS_ENDPOINT_URL_S3`, `AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY`.

Never put them in a chat, an email or this repository.

If you change the backup key, keep the old one for 30 days. Copies made before the change open only with the old key.

## Restore

Restoring creates a new file and never replaces the current database, so you can always go back. Changes made after the copy will be missing, and anything customers deleted since then will return, so delete it again. For a company that closed, look for the emails titled "was deleted from SignalOps" in the operator's mailbox, then close it again in the **Companies** console.

1. See which copies there are. Times in the names are UTC.

   ```bash
   fly ssh console --app signalops -C "python -m signalops.offsite list"
   ```

2. Restore the newest one, or write a name from the list instead of `latest`. Use a new file name each time.

   ```bash
   fly ssh console --app signalops -C "python -m signalops.offsite restore latest /data/restored-1.sqlite3"
   ```

   Go on only if it says `is now /data/restored-1.sqlite3`. If it shows an error, nothing has changed.

3. Tell the app to use the restored file. This restarts it.

   ```bash
   fly secrets set --app signalops SIGNALOPS_DB=/data/restored-1.sqlite3
   ```

4. Open the site, sign in and check that recent work is there.

To go back to the database you had before: `fly secrets unset --app signalops SIGNALOPS_DB`. Work done since step 3 stays in the restored file.

Leave `SIGNALOPS_DB` set for as long as you use the restored file. Do not delete the old file until you are sure you do not need it.

**If the whole server is gone**, create the app and its disk again and deploy. Set all its secrets from your password manager, including the four storage values. Do not run `fly storage create` again, because that makes new, empty storage. Then follow the steps above.

## Run the drill

A copy is only useful if it opens. Once a month, on staging:

```bash
fly ssh console --app signalops-staging -C "python -m signalops.offsite drill"
```

It restores the newest copy to a temporary file, checks it, shows its age and how many rows each table has, and deletes the file. Look for three things:

- It says `opens and is intact`.
- It is less than 26 hours old.
- The numbers look right. For example, `campaigns` is not 0.

## When something is wrong

| Message | What to do |
| --- | --- |
| `Missing: ...` | Set the values it names with `fly secrets set`. |
| `does not open with SIGNALOPS_BACKUP_KEY` | Set the key that was in use when the copy was made. If that is the key you have, try an older copy. |
| `This copy is damaged` | Restore an older copy. |
| `The storage answered 403` | The storage password or name is wrong. Compare them with your password manager. |
| `already exists` | Choose a new file name. |

The storage is separate from the server, but belongs to the same Fly account. Protect that account with two-factor sign-in.
