"""The weekly email and data retention, in a real browser."""

import re
import sqlite3
import time

import pytest

pytest.importorskip("playwright", reason="Install requirements-dev.txt to run browser tests.")
from playwright.sync_api import expect  # noqa: E402

from tests.test_browser import browse, screenshot, serve  # noqa: E402
from tests.test_browser_accounts import Site, no_overflow, settings, sign_in  # noqa: E402


class DatedSite(Site):
    def __init__(self, base_url, database):
        super().__init__(base_url, database)
        self.database = database

    def write(self, *statement):
        connection = sqlite3.connect(self.database, timeout=8)
        with connection:
            connection.execute(*statement)
        connection.close()

    def mail(self, pattern):
        for _ in range(100):
            found = re.findall(pattern, self.log.read_text(encoding="utf-8"))
            if found:
                return found[-1]
            time.sleep(0.1)
        raise AssertionError("No email matched " + pattern)


@pytest.fixture(scope="module")
def site(tmp_path_factory):
    for found in serve(tmp_path_factory.mktemp("updates"), lambda base_url: settings(public=False)(base_url) | {"SIGNALOPS_MONITOR_TICK": "5"}):
        yield DatedSite(*found)


@pytest.fixture
def page(site):
    yield from browse(site.base_url)


def phone(page, name):
    page.set_viewport_size({"width": 390, "height": 844})
    no_overflow(page)
    screenshot(page, name)
    page.set_viewport_size({"width": 1440, "height": 1000})


def in_page(page, method, path, body=None):
    return page.evaluate("""async ([method, path, body]) => {
        const answer = await fetch(path, {method, headers: {'Content-Type': 'application/json'}, body: body && JSON.stringify(body)});
        return answer.status === 204 ? null : answer.json();
    }""", [method, path, body])


def test_an_owner_sees_what_a_setting_would_delete_before_saving_it(page, site):
    sign_in(page, site)
    old = in_page(page, "POST", "/api/campaigns", {"name": "Spring <research>", "mode": "demo"})
    site.write("UPDATE campaigns SET created_at='2020-01-01T00:00:00.000+00:00' WHERE id=?", (old["id"],))
    site.write("UPDATE audit_events SET at='2020-01-01T00:00:00.000+00:00' WHERE target_id=?", (old["id"],))
    page.goto("/app#settings")
    page.get_by_label("Keep each campaign for").select_option("90")
    expect(page.locator("#retention-preview")).to_contain_text("1 campaign would be deleted")
    expect(page.locator("#retention-preview")).to_contain_text("Spring <research>")
    page.locator("#retention-form").scroll_into_view_if_needed()
    screenshot(page, "retention.png")
    phone(page, "retention-phone.png")
    page.locator("#retention-form").get_by_role("button", name="Save").click()
    dialog = page.get_by_role("dialog")
    expect(dialog).to_contain_text("Spring <research>")
    screenshot(page, "retention-confirm.png")
    dialog.get_by_role("button", name="Cancel").click()
    assert in_page(page, "GET", "/api/workspaces")[0]["keep_days"] is None
    page.locator("#retention-form").get_by_role("button", name="Save").click()
    dialog.get_by_role("button", name="Save and delete").click()
    expect(page.locator("#main")).to_contain_text("after 90 days without activity")
    site.write("UPDATE workspaces SET retention_at='2020-01-01T00:00:00+00:00'")
    for _ in range(100):
        if old["id"] not in [item["id"] for item in in_page(page, "GET", "/api/campaigns")]:
            break
        time.sleep(0.1)
    page.goto("/app#audit")
    page.reload()
    expect(page.locator("#main")).to_contain_text("Deleted an unused campaign")
    expect(page.locator("#main")).to_contain_text("Spring <research>, with 0 accounts")


def test_a_person_turns_the_weekly_email_on_and_stops_it_from_the_email(page, site):
    sign_in(page, site)
    page.goto("/app#me")
    page.get_by_role("button", name="Turn on weekly email").click()
    expect(page.get_by_role("button", name="Turn off weekly email")).to_be_visible()
    screenshot(page, "weekly-email.png")
    phone(page, "weekly-email-phone.png")
    sample = in_page(page, "GET", "/api/campaigns")[0]["id"]
    for _ in range(2):  # The sample's second run finds new sources.
        run = in_page(page, "POST", f"/api/campaigns/{sample}/run")
        for _ in range(100):
            if in_page(page, "GET", f"/api/runs/{run['id']}")["status"] == "completed":
                break
            time.sleep(0.1)
    site.write("UPDATE alerts SET created_at=strftime('%Y-%m-%dT%H:%M:%S.000+00:00', 'now', '-1 hour')")
    site.write("UPDATE digests SET next_at='2020-01-01T00:00:00+00:00', covered_to='2020-01-01T00:00:00.000+00:00'")
    link = site.mail(rf"{re.escape(site.base_url)}/unsubscribe\?token=[\w-]+")
    page.context.clear_cookies()
    page.goto(link)
    expect(page.get_by_role("heading", name="Stop the weekly email?")).to_be_visible()
    screenshot(page, "unsubscribe.png")
    phone(page, "unsubscribe-phone.png")
    page.get_by_role("button", name="Stop the weekly email").click()
    expect(page.get_by_role("heading", name="The weekly email is off")).to_be_visible()
    sign_in(page, site)
    page.goto("/app#me")
    expect(page.get_by_role("button", name="Turn on weekly email")).to_be_visible()


def test_a_link_in_an_email_opens_its_own_workspace(page, site):
    sign_in(page, site)
    acme = in_page(page, "POST", "/api/workspaces", {"name": "Acme"})["id"]
    page.goto("about:blank")
    page.goto(f"/app?workspace={acme}#review")
    expect(page.locator("#sidebar .client-switch")).to_contain_text("Acme")
    assert page.url.endswith("/app#review")
    page.goto("about:blank")
    page.goto("/app?workspace=not-mine#review")
    expect(page.locator("#sidebar .client-switch")).to_contain_text("My workspace")


