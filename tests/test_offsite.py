"""Encrypted copies in object storage, against a fake S3. Nothing here reaches a network."""

import hashlib
import logging
import re
import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs

import httpx
import pytest
from cryptography.fernet import Fernet

from signalops import offsite
from signalops.models import CampaignInput
from signalops.store import Store

SETTINGS = {"BUCKET_NAME": "copies", "AWS_ENDPOINT_URL_S3": "https://storage.example", "AWS_REGION": "auto", "AWS_ACCESS_KEY_ID": "id",
            "AWS_SECRET_ACCESS_KEY": "hidden-secret", "SIGNALOPS_BACKUP_KEY": Fernet.generate_key().decode()}
NOW = datetime(2026, 12, 29, 12, tzinfo=UTC)


class FakeS3:
    """One bucket. It refuses what real storage refuses: a wrong address, signature, body hash or missing length."""

    def __init__(self):
        self.objects, self.requests, self.down, self.page = {}, [], False, 1000

    def __call__(self, request):
        self.requests.append(request)
        if self.down:
            raise httpx.ConnectError("hidden-secret refused")
        assert request.url.host == "copies.storage.example" and request.url.scheme == "https"
        body, sent = request.read(), request.headers
        if sent["x-amz-content-sha256"] != hashlib.sha256(body).hexdigest():
            return httpx.Response(400)
        time = datetime.strptime(sent["x-amz-date"], "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
        signed = {name: sent[name] for name in re.search("SignedHeaders=([^,]+)", sent["authorization"])[1].split(";")}
        if sent["authorization"] != offsite.authorization(request.method, request.url, signed, "auto", "id", "hidden-secret", time):
            return httpx.Response(403)
        name = request.url.path[1:]
        if request.method == "PUT":
            assert int(sent["content-length"]) == len(body) and "transfer-encoding" not in sent
            self.objects[name] = body
            return httpx.Response(200)
        if request.method == "DELETE":
            del self.objects[name]
            return httpx.Response(204)
        if name:
            return httpx.Response(200, content=self.objects[name]) if name in self.objects else httpx.Response(404)
        query = parse_qs(request.url.query.decode())
        names = [item for item in sorted(self.objects) if item.startswith(query["prefix"][0]) and item > query.get("continuation-token", ["+/="])[0][3:]]
        page = names[:self.page]
        more = f"<IsTruncated>true</IsTruncated><NextContinuationToken>+/={page[-1]}</NextContinuationToken>" if len(names) > len(page) else ""
        return httpx.Response(200, text="<ListBucketResult>" + "".join(f"<Contents><Key>{item}</Key></Contents>" for item in page) + more + "</ListBucketResult>")


@pytest.fixture(autouse=True)
def s3(monkeypatch):
    for name, value in SETTINGS.items():
        monkeypatch.setenv(name, value)
    fake = FakeS3()
    monkeypatch.setattr(offsite, "client", lambda: httpx.Client(transport=httpx.MockTransport(fake)))
    return fake


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("SIGNALOPS_DB", str(tmp_path / "live.sqlite3"))
    result = Store(tmp_path / "live.sqlite3")
    result.initialize()
    result.create_campaign(CampaignInput(name="Kept"))
    return result


def dump(path):
    with closing(sqlite3.connect(path)) as connection:
        return list(connection.iterdump())


def named(time):
    return offsite.name_for(time)


# ---- Signing -------------------------------------------------------------------------------------

EMPTY = hashlib.sha256(b"").hexdigest()


@pytest.mark.parametrize(("method", "path", "extra", "body", "signature"), [
    ("GET", "test.txt", {"range": "bytes=0-9"}, EMPTY, "f0e8bdb87c964420e857bd35b5d6ed310bd44f0170aba48dd91039c6036bdb41"),
    ("PUT", "test%24file.text", {"date": "Fri, 24 May 2013 00:00:00 GMT", "x-amz-storage-class": "REDUCED_REDUNDANCY"},
     hashlib.sha256(b"Welcome to Amazon S3.").hexdigest(), "98ad721746da40c64f1a55b78f14c238d841ea1380cd77a1b5971af0ece108bd"),
    ("GET", "?max-keys=2&prefix=J", {}, EMPTY, "34b48302e7b5fa45bde8084f4b7868a86f0a534bc59db6670ed5711ef69dc6f7"),
])
def test_signatures_match_the_examples_aws_publishes(method, path, extra, body, signature):
    headers = {"host": "examplebucket.s3.amazonaws.com", "x-amz-content-sha256": body, "x-amz-date": "20130524T000000Z", **extra}
    signed = offsite.authorization(method, httpx.URL("https://examplebucket.s3.amazonaws.com/" + path), headers, "us-east-1", "AKIAIOSFODNN7EXAMPLE",
                                   "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY", datetime(2013, 5, 24, tzinfo=UTC))
    assert signed.startswith("AWS4-HMAC-SHA256 Credential=AKIAIOSFODNN7EXAMPLE/20130524/us-east-1/s3/aws4_request,")
    assert signed.endswith("Signature=" + signature)


# ---- Copying and restoring -----------------------------------------------------------------------

@pytest.mark.parametrize("chunk", [offsite.CHUNK, 5000])
def test_a_copy_is_encrypted_and_restores_equal(store, s3, tmp_path, monkeypatch, chunk):
    monkeypatch.setattr(offsite, "CHUNK", chunk)
    name = offsite.push(store)
    stored = s3.objects[name]
    assert b"SQLite format 3" not in stored and b"Kept" not in stored
    assert len(stored.splitlines()) > 1 or chunk == offsite.CHUNK
    target = tmp_path / "restored.sqlite3"
    assert offsite.restore("latest", target) == name
    assert dump(target) == [line for line in dump(store.path) if "offsite.last_success" not in line]  # Noted after the copy was made.
    assert [item.name for item in Store(target).campaigns()] == ["Kept"]
    assert store.state("offsite.last_success").endswith("+00:00")


def damaged(kind, copy):
    lines = copy.splitlines(keepends=True)
    return {"cut": copy[:-10], "last part missing": b"".join(lines[:-1]), "empty": b"", "parts swapped": b"".join([lines[1], lines[0], *lines[2:]]),
            "more after the end": copy + lines[-1], "one long line": b"x" * (offsite.LONGEST + 10), "not a copy": b"<html>\n"}[kind]


@pytest.mark.parametrize("kind", ["cut", "last part missing", "empty", "parts swapped", "more after the end", "one long line", "not a copy"])
def test_a_damaged_copy_is_refused(store, s3, tmp_path, monkeypatch, kind):
    monkeypatch.setattr(offsite, "CHUNK", 5000)
    name = offsite.push(store)
    s3.objects[name] = damaged(kind, s3.objects[name])
    before = sorted(tmp_path.iterdir())
    with pytest.raises(offsite.OffsiteError):
        offsite.restore(name, tmp_path / "restored.sqlite3")
    assert sorted(tmp_path.iterdir()) == before  # No target, and no part of one.


def test_a_wrong_key_is_refused(store, tmp_path, monkeypatch):
    offsite.push(store)
    before = sorted(tmp_path.iterdir())
    monkeypatch.setenv("SIGNALOPS_BACKUP_KEY", Fernet.generate_key().decode())
    with pytest.raises(offsite.OffsiteError, match="SIGNALOPS_BACKUP_KEY"):
        offsite.restore("latest", tmp_path / "restored.sqlite3")
    assert sorted(tmp_path.iterdir()) == before


def test_an_old_copy_cannot_pass_for_a_new_one(store, s3, tmp_path):
    s3.objects[named(NOW + timedelta(days=900))] = s3.objects.pop(offsite.push(store))
    with pytest.raises(offsite.OffsiteError):
        offsite.restore("latest", tmp_path / "restored.sqlite3")


@pytest.mark.parametrize("existing", ["live.sqlite3", "gone.sqlite3-wal", "gone.sqlite3-journal"])
def test_restoring_never_replaces_a_database(store, tmp_path, existing):
    """SQLite would also apply the journal a deleted database left behind to the restored one."""
    offsite.push(store)
    target = tmp_path / existing.partition("-")[0]
    if target != store.path:
        (tmp_path / existing).write_bytes(b"left behind")
    before = (tmp_path / existing).read_bytes()
    with pytest.raises(offsite.OffsiteError, match="already"):
        offsite.restore("latest", target)
    assert (tmp_path / existing).read_bytes() == before


def test_only_names_this_module_made_can_be_restored(s3, tmp_path):
    s3.objects["notes.txt"] = b"x"
    for name in ("notes.txt", "../live.sqlite3", "latest"):
        with pytest.raises(offsite.OffsiteError):
            offsite.restore(name, tmp_path / "restored.sqlite3")


# ---- Keeping 30 days -----------------------------------------------------------------------------

def test_old_copies_go_but_never_the_newest_or_other_files(s3):
    s3.page = 2  # The list comes in parts.
    old, edge, new = (named(NOW - timedelta(days=days)) for days in (31, 29, 1))
    others = ["signalops-notes.txt", old + ".keep", "other/" + old, "photo.png"]
    s3.objects = dict.fromkeys([old, named(NOW - timedelta(days=60)), edge, new, *others], b"x")
    offsite.prune(NOW)
    assert set(s3.objects) == {edge, new, *others}
    offsite.prune(NOW + timedelta(days=400))
    assert set(s3.objects) == {new, *others}


# ---- The server's tick ---------------------------------------------------------------------------

def puts(s3):
    return sum(item.method == "PUT" for item in s3.requests)


def at(monkeypatch, time):
    monkeypatch.setattr(offsite, "moment", lambda: time)


def test_one_copy_a_day(store, s3, monkeypatch):
    for hours in (0, 1, 11, 12, 13, 36):  # NOW is noon, so a new day starts after 12 hours.
        at(monkeypatch, NOW + timedelta(hours=hours))
        offsite.tick(store)
    assert puts(s3) == len(s3.objects) == 3
    assert store.state("offsite.last_success") == (NOW + timedelta(hours=36)).isoformat()


def test_a_failure_waits_an_hour_and_says_only_what_kind(store, s3, monkeypatch, caplog):
    s3.down = True
    for minutes in (0, 5, 59):
        at(monkeypatch, NOW + timedelta(minutes=minutes))
        offsite.tick(store)
    assert puts(s3) == 1 and store.state("offsite.last_success") is None
    assert "ConnectError" in caplog.text and "hidden-secret" not in caplog.text
    s3.down = False
    at(monkeypatch, NOW + timedelta(minutes=61))
    offsite.tick(Store(store.path))  # A restart in between does not matter.
    assert puts(s3) == 2 and store.state("offsite.last_success")


def test_a_failed_clean_up_does_not_undo_the_copy(store, s3, monkeypatch, caplog):
    def broken(time):
        raise httpx.ReadTimeout("slow")

    monkeypatch.setattr(offsite, "prune", broken)
    offsite.tick(store)
    assert puts(s3) == 1 and store.state("offsite.last_success") and "ReadTimeout" in caplog.text


def test_nothing_happens_until_it_is_set_up(store, s3, monkeypatch, caplog):
    caplog.set_level(logging.INFO)
    for name in SETTINGS:
        monkeypatch.setenv(name, "")
    offsite.tick(store)
    assert not offsite.configured() and s3.requests == [] and caplog.text == ""


def test_half_set_up_is_logged_once_an_hour(store, s3, monkeypatch, caplog):
    monkeypatch.setenv("SIGNALOPS_BACKUP_KEY", " ")
    offsite.tick(store)
    offsite.tick(store)
    assert not offsite.configured() and s3.requests == []
    assert [item.getMessage().count("SIGNALOPS_BACKUP_KEY") for item in caplog.records] == [1]


def test_fly_does_not_have_to_set_a_region(monkeypatch):
    monkeypatch.delenv("AWS_REGION")
    assert offsite.configured() and offsite.settings().region == "auto"


def test_tick_never_raises(tmp_path, caplog):
    offsite.tick(Store(tmp_path / "missing" / "none.sqlite3"))
    assert "OperationalError" in caplog.text


# ---- Command line --------------------------------------------------------------------------------

def test_the_commands(store, s3, tmp_path, capsys):
    assert offsite.main(["push"]) == 0
    name = capsys.readouterr().out.strip().splitlines()[-1]
    assert name in s3.objects
    assert offsite.main(["list"]) == 0
    assert name in capsys.readouterr().out
    target = tmp_path / "restored.sqlite3"
    assert offsite.main(["restore", "latest", str(target)]) == 0 and target.is_file()
    assert offsite.main(["restore", "latest", str(target)]) == 1
    assert "already" in capsys.readouterr().err


def test_a_drill_shows_counts_and_leaves_nothing(store, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path / "temp"))
    (tmp_path / "temp").mkdir()
    offsite.push(store)
    assert offsite.main(["drill"]) == 0
    output = capsys.readouterr().out
    assert re.search(r"campaigns +1\b", output) and "0 hours old" in output and "Kept" not in output
    assert list((tmp_path / "temp").iterdir()) == []


@pytest.mark.parametrize(("name", "value"), [("SIGNALOPS_BACKUP_KEY", ""), ("SIGNALOPS_BACKUP_KEY", "short"), ("BUCKET_NAME", "a/b"), ("AWS_ENDPOINT_URL_S3", "http://storage.example")])
def test_wrong_settings_are_explained(store, s3, monkeypatch, capsys, name, value):
    monkeypatch.setenv(name, value)
    assert offsite.main(["push"]) == 1
    error = capsys.readouterr().err
    assert name in error and "hidden-secret" not in error and s3.requests == []


def test_trouble_is_explained_without_secrets(store, s3, monkeypatch, capsys):
    assert offsite.main(["drill"]) == 1
    assert "no copies" in capsys.readouterr().err
    s3.down = True
    assert offsite.main(["push"]) == 1
    error = capsys.readouterr().err
    assert "ConnectError" in error and "hidden-secret" not in error
    s3.down = False
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "other")
    assert offsite.main(["list"]) == 1
    assert "403" in capsys.readouterr().err
    monkeypatch.setenv("SIGNALOPS_DB", str(store.path) + "x")
    assert offsite.main(["push"]) == 1
    assert "No database" in capsys.readouterr().err
