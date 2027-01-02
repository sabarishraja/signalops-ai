"""A company proves its email domain with a DNS record. The record is simulated: `dns_lookup.txt` is the one way out."""

import sqlite3
from datetime import timedelta

import dns.exception
import dns.message
import dns.name
import dns.resolver
import pytest

from signalops import accounts, dns_lookup, sso
from tests.people import join, person, register, sign_in
from tests.test_sso import ANA, BO, EVE, approve, audit, company_id, configure, home, idp, operator, owned_side, server, signed_in, sso_in, url  # noqa: F401


@pytest.fixture
def ana(server):  # noqa: F811
    return register(ANA)


@pytest.fixture
def zone(monkeypatch):
    """What DNS answers: a list of values for each name, or an exception."""
    records = {}

    def txt(name):
        found = records.get(name, [])
        if isinstance(found, Exception):
            raise found
        return found

    monkeypatch.setattr(dns_lookup, "txt", txt)
    return records


def domains(client, workspace=None):
    return f"/api/workspaces/{workspace or home(client)}/domains"


def ask(client, domain="acme.example"):
    response = client.post(domains(client), json={"domain": domain})
    assert response.status_code == 201, response.text
    return next(item for item in response.json()["pending"] if item["domain"] == domain)


def check(client, domain="acme.example"):
    return client.post(f"{domains(client)}/{domain}/check")


def add(zone, record):
    zone[record["name"]] = ["v=spf1 -all", record["value"]]


def test_a_record_in_dns_approves_the_domain(ana, zone, idp, operator):  # noqa: F811
    record = ask(ana)
    assert record["name"] == "_signalops.acme.example" and record["value"].startswith("signalops-verify=")
    assert len(record["value"]) > 40
    missing = check(ana)
    assert missing.status_code == 409 and "No record was found" in missing.json()["detail"]
    add(zone, record)
    answer = check(ana)
    assert answer.status_code == 200
    assert answer.json()["domains"] == ["acme.example"] and answer.json()["pending"] == []
    assert ("company.domain_proven", "acme.example, by DNS record") in audit(ana)
    assert operator.get(f"/api/operator/companies/{company_id(operator)}").json()["domains"] == ["acme.example"]
    assert configure(ana, idp).status_code == 200
    bo, place = sso_in(idp, BO)
    assert place == "/app" and signed_in(bo) == BO


def test_asking_again_keeps_the_code_and_another_company_gets_its_own(ana, zone):
    eve = register(EVE, "Beta", "beta.example")
    first = ask(ana)
    assert ask(ana, "acme.example") == first
    assert ask(eve)["value"] != first["value"]
    add(zone, first)
    wrong = check(eve)
    assert wrong.status_code == 409 and "different value" in wrong.json()["detail"]
    assert first["value"] not in wrong.text
    assert check(ana).status_code == 200


def test_only_someone_who_proved_it_learns_that_a_domain_is_taken(ana, zone, operator):  # noqa: F811
    assert approve(operator).status_code == 201
    eve = register(EVE, "Beta", "beta.example")
    record = ask(eve)
    assert "used" not in check(eve).json()["detail"]
    add(zone, record)
    taken = check(eve)
    assert taken.status_code == 409 and "already used by another company" in taken.json()["detail"] and "Acme" not in taken.text
    assert eve.get(url(eve)).json()["domains"] == []


def test_an_old_record_proves_nothing_after_the_domain_is_removed(ana, zone, operator):  # noqa: F811
    record = ask(ana)
    add(zone, record)
    assert check(ana).status_code == 200
    assert check(ana).status_code == 404
    assert operator.delete(f"/api/operator/companies/{company_id(operator)}/domains/acme.example").status_code == 200
    ana = sign_in(ANA)  # Removing a domain signs out everyone there.
    assert check(ana).status_code == 404
    assert ask(ana)["value"] != record["value"]
    assert check(ana).status_code == 409


def test_a_domain_approved_by_hand_needs_no_code(ana, zone, operator):  # noqa: F811
    add(zone, ask(ana))
    assert approve(operator).status_code == 201
    assert ana.get(url(ana)).json()["pending"] == []
    again = ana.post(domains(ana), json={"domain": "acme.example"})
    assert again.status_code == 409 and "already approved" in again.json()["detail"]
    operator.delete(f"/api/operator/companies/{company_id(operator)}/domains/acme.example")
    assert check(sign_in(ANA)).status_code == 404


def test_a_code_expires(ana, zone, monkeypatch):
    record = ask(ana)
    add(zone, record)
    later = accounts.moment() + sso.CODE_LIFETIME + timedelta(minutes=1)
    monkeypatch.setattr(sso, "moment", lambda: later)
    assert ana.get(url(ana)).json()["pending"] == []
    assert check(ana).status_code == 404
    assert ask(ana)["value"] != record["value"]


def test_a_code_cancelled_during_the_lookup_approves_nothing(ana, zone, monkeypatch):
    record, place = ask(ana), domains(ana)

    def txt(name):
        assert ana.delete(f"{place}/acme.example").status_code == 200  # The lookup holds no lock on the database.
        return [record["value"]]

    monkeypatch.setattr(dns_lookup, "txt", txt)
    assert check(ana).status_code == 404
    assert ana.get(url(ana)).json()["domains"] == []


def test_an_alias_is_not_proof(ana, zone):
    """A wildcard alias to a hosting company would let that company's other customers answer for the domain."""
    record = ask(ana)
    zone[record["name"]] = dns_lookup.Alias()
    answer = check(ana)
    assert answer.status_code == 409 and "CNAME" in answer.json()["detail"]
    assert ana.get(url(ana)).json()["domains"] == []


def test_removing_a_domain_ends_a_code_the_previous_release_left(ana, zone, operator, tmp_path):  # noqa: F811
    """After a rollback the operator may approve a domain by hand, in a release that knows nothing of codes."""
    add(zone, ask(ana))
    with sqlite3.connect(next(tmp_path.rglob("*.sqlite3"))) as connection:
        connection.execute("INSERT INTO company_domains VALUES ('acme.example', ?, '2027-01-01')", (company_id(operator),))
    own = check(ana)
    assert own.status_code == 409 and "already approved for your company" in own.json()["detail"]
    assert operator.delete(f"/api/operator/companies/{company_id(operator)}/domains/acme.example").status_code == 200
    assert check(sign_in(ANA)).status_code == 404


def test_slow_dns_cannot_use_up_the_server(ana, zone, monkeypatch):
    add(zone, ask(ana))
    taken = [sso.DNS_TURNS.acquire(blocking=False) for _ in range(sso.DNS_AT_ONCE)]
    assert all(taken)
    try:
        assert check(ana).status_code == 429
    finally:
        for _ in taken:
            sso.DNS_TURNS.release()
    zone["_signalops.acme.example"] = dns_lookup.DnsDown()
    assert [check(ana).status_code for _ in range(sso.DNS_AT_ONCE + 1)] == [502] * (sso.DNS_AT_ONCE + 1)  # Each gives its turn back.


def test_cancelling(ana):
    ask(ana)
    assert ana.delete(f"{domains(ana)}/acme.example").json()["pending"] == []
    assert ana.delete(f"{domains(ana)}/acme.example").status_code == 404


def test_when_dns_does_not_answer(ana, zone):
    record = ask(ana)
    zone[record["name"]] = dns_lookup.DnsDown()
    answer = check(ana)
    assert answer.status_code == 502 and "Try again" in answer.json()["detail"]
    assert ana.get(url(ana)).json()["pending"] == [record]


@pytest.mark.parametrize("domain", ["gmail.com", "not a domain", "localhost", "127.0.0.1", "-"])
def test_domains_nobody_can_own(ana, domain):
    assert ana.post(domains(ana), json={"domain": domain}).status_code == 422


def test_the_limits(ana, zone, monkeypatch):
    for number in range(sso.MAX_CODES):
        ask(ana, f"acme{number}.example")
    assert ana.post(domains(ana), json={"domain": "one-more.example"}).status_code == 409
    assert ask(ana, "acme0.example")
    monkeypatch.setattr(sso, "DOMAIN_CHECKS_HOURLY", 2)
    assert [check(ana, "acme0.example").status_code for _ in range(3)] == [409, 409, 429]


def test_only_an_owner_of_the_first_workspace(ana, zone):
    member = join(ana, BO, "member", home(ana))
    path = domains(ana)
    ask(ana)
    key = ana.post(f"/api/workspaces/{home(ana)}/keys", json={"name": "K", "role": "member"}).json()["key"]
    script = person()
    script.headers["Authorization"] = f"Bearer {key}"
    for client in (member, script):
        assert client.post(path, json={"domain": "other.example"}).status_code == 403
        assert client.post(f"{path}/acme.example/check").status_code == 403
        assert client.delete(f"{path}/acme.example").status_code == 403
    side = owned_side(ana, member)["id"]
    assert member.post(domains(member, side), json={"domain": "other.example"}).status_code == 403


def test_codes_go_with_the_company(ana, tmp_path):
    ask(ana)
    assert ana.request("DELETE", "/api/me", json={"email": ANA}).status_code == 204
    path = next(tmp_path.rglob("*.sqlite3"))
    with sqlite3.connect(path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM domain_codes").fetchone()[0] == 0


class Answer:
    def __init__(self, *strings):
        self.strings = strings


class Answers(list):
    canonical_name = dns.name.from_text("_signalops.acme.example.")


def test_an_alias_is_noticed(monkeypatch):
    found = Answers([Answer(b"signalops-verify=abc")])
    found.canonical_name = dns.name.from_text("tenant.hoster.example.")
    monkeypatch.setattr(dns.resolver.Resolver, "__init__", lambda self: None)
    monkeypatch.setattr(dns.resolver.Resolver, "resolve", lambda self, *args, **options: found)
    with pytest.raises(dns_lookup.Alias):
        dns_lookup.txt("_signalops.acme.example")


@pytest.mark.parametrize("outcome, expected", [
    (Answers([Answer(b"signalops-", b"verify=abc"), Answer(b"\xff")]), ["signalops-verify=abc", "\ufffd"]),
    (dns.resolver.NXDOMAIN(), []),
    (dns.resolver.NoAnswer(response=dns.message.make_response(dns.message.make_query("a.example", "TXT"))), []),
])
def test_reading_dns(monkeypatch, outcome, expected):
    def resolve(self, name, kind, **options):
        assert (name, kind) == ("_signalops.acme.example.", "TXT") and options["lifetime"] <= 5
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr(dns.resolver.Resolver, "__init__", lambda self: None)
    monkeypatch.setattr(dns.resolver.Resolver, "resolve", resolve)
    assert dns_lookup.txt("_signalops.acme.example") == expected


@pytest.mark.parametrize("error", [dns.exception.Timeout(), dns.resolver.NoNameservers(), dns.resolver.NoResolverConfiguration(), OSError("no network")])
def test_a_resolver_that_fails(monkeypatch, error):
    def fail(self):
        raise error

    monkeypatch.setattr(dns.resolver.Resolver, "__init__", fail)
    with pytest.raises(dns_lookup.DnsDown):
        dns_lookup.txt("_signalops.acme.example")
