"""A company sets up single sign-on, the operator approves its domain and a colleague signs in. In a real browser, with a
fake provider: the server's requests to it are answered in its own process, and its sign-in page by Playwright."""

import json
import os
from pathlib import Path

import pytest

pytest.importorskip("playwright", reason="Install requirements-dev.txt to run browser tests.")
from playwright.sync_api import expect  # noqa: E402

from tests import test_browser  # noqa: E402
from tests.test_browser_accessibility import CHECK  # noqa: E402
from tests.idp import CLIENT_ID, ISSUER, SECRET, FakeIdp  # noqa: E402
from tests.test_browser import browse, screenshot, serve  # noqa: E402
from tests.test_browser_accounts import OWNER, Site, no_overflow, sign_in  # noqa: E402
from tests.test_browser_companies import ANA, register, service_settings  # noqa: E402

BO = "bo@acme.example"
# DNS has no record at the first look and the right one from the second.
FAKE_DNS = """
from signalops import dns_lookup, sso
looks, record_for = [], sso.record_for
def remember(domain, code):
    looks.append(record_for(domain, code)["value"])
    return record_for(domain, code)
sso.record_for = remember
asked = []
def txt(name):
    asked.append(name)
    return [looks[-1]] if len(asked) > 1 else []
dns_lookup.txt = txt
"""
FAKE_PROVIDER = "from signalops import oidc\nfrom tests.idp import FakeIdp\noidc.fetch_json = FakeIdp().fetch\n"


@pytest.fixture(scope="module")
def site(tmp_path_factory):
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(test_browser, "BROWSER_SERVER", FAKE_PROVIDER + FAKE_DNS + test_browser.BROWSER_SERVER)
        for found in serve(tmp_path_factory.mktemp("sso"), service_settings):
            yield Site(*found)


@pytest.fixture
def page(site):
    yield from browse(site.base_url)


def at_the_provider(page, site, email, **claims):
    """The provider's page signs `email` in at once and sends the browser back."""
    idp = FakeIdp()

    def answer(route):
        back = site.base_url + idp.answer(route.request.url, email, **claims)
        route.fulfill(content_type="text/html", body=f"<script>location.replace({json.dumps(back)})</script>")

    page.route(ISSUER + "/authorize**", answer)


def as_person(page, site, email):
    page.context.clear_cookies()
    page.context.add_cookies(site.cookies[email])


def both_sizes(page, name, part=None):
    """The page at both widths, and one part of it that sits below the first screen."""
    for width, ending in ((1440, ""), (390, "-phone")):
        page.set_viewport_size({"width": width, "height": 1000})
        no_overflow(page)
        screenshot(page, name + ending + ".png")
        if part and os.getenv("SIGNALOPS_SCREENSHOTS"):
            part.screenshot(path=Path(os.environ["SIGNALOPS_SCREENSHOTS"]) / f"{name}{ending}-panel.png")
    page.set_viewport_size({"width": 1440, "height": 1000})


def test_a_company_sets_it_up_and_a_colleague_signs_in(page, site):
    register(page, site, ANA, "Acme", "acme.example")
    page.goto("/app#settings")
    panel = page.locator(".panel").filter(has=page.get_by_role("heading", name="Single sign-on"))
    expect(panel).to_contain_text("Not set up")
    expect(panel).to_contain_text("/api/auth/sso/callback")
    page.get_by_label("Issuer").fill("https://wrong.internal")
    page.get_by_label("Client ID").fill(CLIENT_ID)
    page.get_by_label("Client secret").fill(SECRET)
    page.get_by_role("button", name="Save single sign-on").click()
    expect(page.locator("#sso-error")).to_contain_text("public https address")
    page.get_by_label("Issuer").fill(ISSUER)
    page.get_by_role("button", name="Save single sign-on").click()
    expect(panel).to_contain_text("Waiting for an email domain")
    expect(page.get_by_label("Client secret")).to_have_value("")
    both_sizes(page, "sso-settings", panel)

    page.context.clear_cookies()
    sign_in(page, site, OWNER)
    page.goto("/app#companies")
    page.get_by_role("link", name="Acme", exact=True).click()
    page.get_by_label("Approve an email domain").fill("gmail.com")
    page.get_by_role("button", name="Approve domain").click()
    expect(page.locator("#domain-error")).to_contain_text("mailboxes to anyone")
    page.get_by_label("Approve an email domain").fill("acme.example")
    page.get_by_role("button", name="Approve domain").click()
    expect(page.get_by_role("button", name="Remove acme.example")).to_be_visible()
    expect(page.locator("#main")).to_contain_text("Approved a domain")
    both_sizes(page, "sso-operator", panel)

    page.context.clear_cookies()
    at_the_provider(page, site, BO)
    page.goto("/signin")
    page.get_by_label("Work email").fill(BO)
    page.get_by_role("button", name="Email me a link").click()
    expect(page.get_by_role("button", name="Continue with single sign-on")).to_be_focused()
    both_sizes(page, "sso-signin")
    page.get_by_role("button", name="Continue with single sign-on").click()
    page.wait_for_url("**/app*")
    expect(page.locator("#sidebar")).to_contain_text(BO)

    as_person(page, site, ANA)
    page.goto("/app#settings")
    page.reload()
    expect(panel).to_contain_text("Working")
    page.get_by_label("New people join as").select_option("member")
    expect(page.locator("#toast")).to_contain_text("join as members")
    page.get_by_role("button", name="Require single sign-on").click()
    expect(page.get_by_role("button", name="Allow emailed links again")).to_be_visible()
    both_sizes(page, "sso-required", panel)
    page.goto("/app#audit")
    expect(page.locator("#main")).to_contain_text("Required single sign-on")
    expect(page.locator("#main")).to_contain_text("Signed in with single sign-on")


def test_a_company_proves_its_own_domain(page, site):
    register(page, site, "cleo@cedar.example", "Cedar", "cedar.example")
    page.evaluate("() => { navigator.clipboard.writeText = async text => { window.copied = text; }; }")
    page.goto("/app#settings")
    panel = page.locator(".panel").filter(has=page.get_by_role("heading", name="Single sign-on"))
    page.get_by_label("Add an email domain").fill("gmail.com")
    page.get_by_role("button", name="Add domain").click()
    expect(page.locator("#ask-domain-error")).to_contain_text("mailboxes to anyone")
    page.get_by_label("Add an email domain").fill("cedar.example")
    page.get_by_role("button", name="Add domain").click()
    expect(panel).to_contain_text("_signalops.cedar.example")
    page.evaluate("() => { navigator.clipboard.writeText = async text => { window.copied = text; }; }")
    page.get_by_role("button", name="Copy value for cedar.example").click()
    page.wait_for_function("window.copied?.startsWith('signalops-verify=')")
    page.get_by_role("button", name="Check cedar.example").click()
    expect(panel.get_by_role("alert").filter(has_text="No record was found")).to_be_visible()
    assert page.evaluate(CHECK) == []
    both_sizes(page, "domain-proof", panel)
    page.get_by_label("Issuer").fill(ISSUER)
    page.get_by_label("Client secret").fill(SECRET)
    page.get_by_role("button", name="Check cedar.example").click()
    expect(page.locator("#toast")).to_contain_text("cedar.example is approved")
    expect(page.get_by_role("button", name="Check cedar.example")).to_have_count(0)
    expect(page.get_by_label("Issuer")).to_have_value(ISSUER)  # What was typed beside it stays.
    expect(page.get_by_label("Client secret")).to_have_value(SECRET)
    expect(panel).to_contain_text("cedar.example")
    page.goto("/app#audit")
    expect(page.locator("#main")).to_contain_text("Proved an email domain")


def test_a_refused_sign_in_explains_itself(page, site):
    at_the_provider(page, site, "bo@elsewhere.example")
    page.goto("/signin")
    page.get_by_label("Work email").fill(BO)
    page.get_by_role("button", name="Email me a link").click()
    page.get_by_role("button", name="Continue with single sign-on").click()
    expect(page.get_by_role("alert")).to_contain_text("cannot sign in this way")
    assert "#" not in page.url
    page.goto("about:blank")
    page.goto("/signin#sso=<b>constructor</b>")
    expect(page.get_by_role("alert")).to_have_text("Signing in did not work. Try again.")


def test_an_emailed_link_is_still_offered(page, site):
    page.goto("/signin")
    page.get_by_label("Work email").fill("cy@acme.example")
    page.get_by_role("button", name="Email me a link").click()
    page.get_by_role("button", name="Email me a link instead").click()
    expect(page.locator("#signin")).to_contain_text("If your company requires single sign-on, no link is sent.")


def test_the_settings_page_with_it_required(page, site):
    page.context.add_cookies(site.cookies[ANA])
    page.goto("/app#settings")
    heading = page.get_by_role("heading", name="Single sign-on")
    expect(heading).to_be_visible()
    no_overflow(page)
