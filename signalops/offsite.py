"""Encrypted copies of the database in object storage, away from the server's disk. See docs/backups.md.

    python -m signalops.offsite push | list | restore <name|latest> <target> | drill

A copy is encrypted here, before it leaves the machine. It is a text file with one encrypted part per line, so a large
database never has to fit in memory. Each part carries the copy's name, its own number and whether it is the last, all
under the encryption, so a copy that was cut short, reordered or renamed is refused.
"""

import argparse
import hashlib
import hmac
import html
import logging
import os
import re
import shutil
import sqlite3
import sys
import tempfile
import zlib
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from io import BufferedReader
from pathlib import Path
from typing import IO
from urllib.parse import quote, urlsplit

import httpx
from cryptography.fernet import Fernet, InvalidToken
from dotenv import load_dotenv

from .store import Store

LOG = logging.getLogger("signalops.offsite")
ROOT = Path(__file__).resolve().parents[1]
REQUIRED = ("BUCKET_NAME", "AWS_ENDPOINT_URL_S3", "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "SIGNALOPS_BACKUP_KEY")
LAST_SUCCESS, LAST_ATTEMPT = "offsite.last_success", "offsite.last_attempt"  # Keys in the service state.
KEEP, RETRY = timedelta(days=30), timedelta(hours=1)
CHUNK = 4 * 1024 * 1024
LONGEST = 2 * CHUNK  # An encrypted part is at most about 1.4 times its chunk. A longer line is not ours.
PREFIX = "signalops-"
NAME = r"signalops-\d{8}-\d{6}-\d{6}\.sqlite3\.enc"  # Only objects with such a name are ever listed, restored or deleted.
EMPTY = hashlib.sha256(b"").hexdigest()


class OffsiteError(Exception):
    """What went wrong, in words that are safe to print."""


@dataclass(frozen=True)
class Settings:
    base: str  # https://<bucket>.<storage host>
    region: str
    key_id: str
    secret: str = field(repr=False)
    fernet: Fernet = field(repr=False)


def moment() -> datetime:
    return datetime.now(UTC)


def missing() -> list[str]:
    return [name for name in REQUIRED if not os.getenv(name, "").strip()]


def configured() -> bool:
    return not missing()


def settings() -> Settings:
    if names := missing():
        raise OffsiteError(f"Off-site copies are not set up. Missing: {', '.join(names)}. See docs/backups.md.")
    bucket, endpoint, key_id, secret, key = (os.environ[name].strip() for name in REQUIRED)
    host = urlsplit(endpoint)
    if host.scheme != "https" or not host.netloc or host.path.strip("/") or host.query:
        raise OffsiteError("AWS_ENDPOINT_URL_S3 must be an https address without a path.")
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,61}[a-z0-9]", bucket):
        raise OffsiteError("BUCKET_NAME may only have small letters, digits and dashes.")
    try:
        fernet = Fernet(key.encode())
    except ValueError as exc:
        raise OffsiteError("SIGNALOPS_BACKUP_KEY is not a valid key. Create one with: "
                           'python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"') from exc
    # The bucket goes in the host name: Fly's storage refuses the older https://host/bucket form for new buckets.
    return Settings(f"https://{bucket}.{host.netloc}", os.getenv("AWS_REGION", "").strip() or "auto", key_id, secret, fernet)


# ---- Storage -------------------------------------------------------------------------------------

def client() -> httpx.Client:
    return httpx.Client(timeout=60)


def authorization(method: str, url: httpx.URL, headers: dict[str, str], region: str, key_id: str, secret: str, time: datetime) -> str:
    """The Authorization header of AWS Signature Version 4. `headers` are the ones to sign, with lower-case names."""
    path, _, query = url.raw_path.decode().partition("?")
    names = ";".join(sorted(headers))
    canonical = "\n".join([method, path, "&".join(sorted(query.split("&"))), *(f"{name}:{headers[name].strip()}" for name in sorted(headers)), "",
                           names, headers["x-amz-content-sha256"]])
    scope = f"{time:%Y%m%d}/{region}/s3/aws4_request"
    signature = ("AWS4" + secret).encode()
    for part in (*scope.split("/"), f"AWS4-HMAC-SHA256\n{time:%Y%m%dT%H%M%SZ}\n{scope}\n{hashlib.sha256(canonical.encode()).hexdigest()}"):
        signature = hmac.digest(signature, part.encode(), "sha256")
    return f"AWS4-HMAC-SHA256 Credential={key_id}/{scope},SignedHeaders={names},Signature={signature.hex()}"


def call(method: str, name: str = "", query: dict[str, str] | None = None, body: BufferedReader | None = None, into: IO[bytes] | None = None) -> str:
    """One signed request. The answer goes to `into`, or comes back as text."""
    chosen, time = settings(), moment()
    url = httpx.URL(f"{chosen.base}/{name}" + ("?" + "&".join(f"{key}={quote(value, safe='')}" for key, value in query.items()) if query else ""))
    sha256 = EMPTY
    if body:
        sha256 = hashlib.file_digest(body, "sha256").hexdigest()
        body.seek(0)
    headers = {"host": url.netloc.decode(), "x-amz-content-sha256": sha256, "x-amz-date": f"{time:%Y%m%dT%H%M%SZ}"}
    headers["authorization"] = authorization(method, url, headers, chosen.region, chosen.key_id, chosen.secret, time)
    with client() as http, http.stream(method, url, headers=headers, content=body) as response:
        if not response.is_success:
            raise OffsiteError(f"The storage answered {response.status_code} to {method}."
                               + (" Check the access key and the bucket name." if response.status_code in (401, 403) else ""))
        if into is None:
            return response.read().decode(errors="replace")
        for part in response.iter_bytes():
            into.write(part)
    return ""


def name_for(time: datetime) -> str:
    return f"{PREFIX}{time:%Y%m%d-%H%M%S-%f}.sqlite3.enc"


def made_at(name: str) -> datetime:
    return datetime.strptime(name, f"{PREFIX}%Y%m%d-%H%M%S-%f.sqlite3.enc").replace(tzinfo=UTC)


def copies() -> list[str]:
    """The names of our copies, oldest first."""
    names: set[str] = set()
    query = {"list-type": "2", "prefix": PREFIX}
    for _ in range(100):  # Each answer holds up to 1,000 names.
        answer = call("GET", query=query)
        names.update(re.findall(f"<Key>({NAME})</Key>", answer))
        token = re.search("<NextContinuationToken>([^<]+)</NextContinuationToken>", answer)
        if not token:
            return sorted(names)
        query = {"continuation-token": html.unescape(token[1]), "list-type": "2", "prefix": PREFIX}
    raise OffsiteError("The storage holds too many files to list.")


# ---- Encryption ----------------------------------------------------------------------------------

def label(name: str, number: int, last: bool) -> bytes:
    return f"{name}|{number}|{'last' if last else 'more'}|".encode()


def encrypt(source: IO[bytes], target: IO[bytes], name: str, fernet: Fernet) -> None:
    number, part = 0, source.read(CHUNK)
    while True:
        following = source.read(CHUNK)
        target.write(fernet.encrypt(label(name, number, last=not following) + zlib.compress(part)) + b"\n")
        if not following:
            return
        number, part = number + 1, following


def decrypt(source: IO[bytes], target: IO[bytes], name: str, fernet: Fernet) -> None:
    number, last = 0, False
    while line := source.readline(LONGEST):
        try:
            part = fernet.decrypt(line.rstrip(b"\n"))
        except InvalidToken as exc:
            raise OffsiteError("This copy does not open with SIGNALOPS_BACKUP_KEY. Either the key was changed after the copy was made, "
                               "or the file is damaged.") from exc
        last = part.startswith(label(name, number, last=True))
        if not last and not part.startswith(label(name, number, last=False)):
            raise OffsiteError("This copy is damaged: its parts are not in order, or it was renamed.")
        target.write(zlib.decompress(part[len(label(name, number, last)):]))
        number += 1
        if last:
            break
    if not last or source.read(1):
        raise OffsiteError("This copy is damaged: it was cut short, or something was added.")


# ---- What people and the server do ---------------------------------------------------------------

def push(store: Store) -> str:
    """Copy, check, encrypt and upload the live database, and note the time. Returns the copy's name."""
    fernet, time = settings().fernet, moment()
    name = name_for(time)
    with tempfile.TemporaryDirectory(prefix="signalops-") as folder:
        plain, sealed = Path(folder) / "copy.sqlite3", Path(folder) / "copy.enc"
        store.backup(plain)
        with plain.open("rb") as source, sealed.open("wb") as target:
            encrypt(source, target, name, fernet)
        with sealed.open("rb") as body:
            call("PUT", name, body=body)
    store.set_state(LAST_SUCCESS, time.isoformat())
    return name


def prune(time: datetime) -> None:
    """Delete our copies older than 30 days, but never the newest, however old it is."""
    for name in copies()[:-1]:
        if made_at(name) < time - KEEP:
            call("DELETE", name)


def restore(name: str, target: Path) -> str:
    """Download and decrypt a copy to `target`, which must not exist yet. It appears only once it is complete and checked."""
    fernet = settings().fernet
    # A journal left by a deleted database would be applied to the restored one, and damage it.
    for path in (target, *(target.with_name(target.name + end) for end in ("-wal", "-shm", "-journal"))):
        if path.exists():
            raise OffsiteError(f"{path} already exists. Choose a new file name: restoring never replaces anything.")
    if name == "latest":
        found = copies()
        if not found:
            raise OffsiteError("There are no copies in the storage.")
        name = found[-1]
    elif not re.fullmatch(NAME, name):
        raise OffsiteError("That is not the name of a copy. Run `list` to see them.")
    target.parent.mkdir(parents=True, exist_ok=True)
    # A folder beside the target, so the last step is a rename on one disk and nothing half-finished has the target's name.
    with tempfile.TemporaryDirectory(prefix="restoring-", dir=target.parent) as folder:
        sealed, plain = Path(folder) / "copy.enc", Path(folder) / "copy.sqlite3"
        with sealed.open("w+b") as download, plain.open("wb") as output:
            call("GET", name, into=download)
            download.seek(0)
            decrypt(download, output, name, fernet)
        Store(plain).row_counts()  # Raises when the database is not intact.
        if sys.platform != "win32" and os.geteuid() == 0:
            # `fly ssh console` works as root, and the server, which does not, must be able to write to the file.
            owner = target.parent.stat()
            shutil.chown(plain, owner.st_uid, owner.st_gid)
        if target.exists():
            raise OffsiteError(f"{target} already exists.")
        plain.rename(target)
    return name


def drill() -> str:
    """Restore the newest copy to a temporary file, check it, delete it, and report its age and row counts."""
    with tempfile.TemporaryDirectory(prefix="signalops-") as folder:
        target = Path(folder) / "drill.sqlite3"
        name = restore("latest", target)
        counts = Store(target).row_counts()
    hours = int((moment() - made_at(name)).total_seconds() // 3600)
    return "\n".join([f"{name} opens and is intact. It is {hours} hours old.", *(f"  {table:26}{count}" for table, count in counts.items())])


def _since(store: Store, key: str) -> datetime | None:
    try:
        return datetime.fromisoformat(store.state(key) or "")
    except ValueError:
        return None


def tick(store: Store) -> None:
    """The server's nightly copy: the first tick of each day (UTC) makes one, and a failure is tried again after an hour.
    It never raises. An upload can take minutes, so call it from a worker thread."""
    names = missing()
    if len(names) == len(REQUIRED):
        return
    try:
        time = moment()
        attempt, success = _since(store, LAST_ATTEMPT), _since(store, LAST_SUCCESS)
        if (attempt and abs(time - attempt) < RETRY) or (success and success.date() == time.date()):
            return
        store.set_state(LAST_ATTEMPT, time.isoformat())  # First, so a crash or restart does not repeat it at once.
        if names:
            LOG.error("Off-site copies are off, because these settings are missing: %s.", ", ".join(names))
            return
        push(store)
    except Exception as exc:
        LOG.error("The off-site copy failed (%s).", type(exc).__name__)
        return
    try:
        prune(time)
    except Exception as exc:  # The new copy is safe. Old ones are tried again tomorrow.
        LOG.error("Old off-site copies could not be deleted (%s).", type(exc).__name__)


def main(arguments: list[str] | None = None) -> int:
    load_dotenv(ROOT / ".env")
    database = Path(os.environ.get("SIGNALOPS_DB") or ROOT / "data" / "signalops.sqlite3")
    parser = argparse.ArgumentParser(prog="python -m signalops.offsite", description="Encrypted copies of the database, away from this server.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("push", help="make a copy now")
    commands.add_parser("list", help="show the copies, oldest first")
    back = commands.add_parser("restore", help="bring a copy back to a new file")
    back.add_argument("name", help="a name from `list`, or `latest`")
    back.add_argument("target", type=Path, help="the file to create")
    commands.add_parser("drill", help="check that the newest copy can be restored, and keep nothing")
    options = parser.parse_args(arguments)
    try:
        if options.command == "push":
            if not database.is_file():
                raise OffsiteError(f"No database at {database}.")
            print(push(Store(database)))
        elif options.command == "list":
            print("\n".join(copies()) or "There are no copies in the storage.")
        elif options.command == "restore":
            print(f"{restore(options.name, options.target)} is now {options.target}.")
        else:
            print(drill())
    except OffsiteError as exc:
        print(exc, file=sys.stderr)
        return 1
    except (OSError, sqlite3.Error, httpx.HTTPError) as exc:
        print(f"This did not work ({type(exc).__name__}). Nothing was replaced.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
