"""Every page, on a wide screen and a phone, against the part of WCAG 2.2 AA that code can check."""

from pathlib import Path

import pytest

pytest.importorskip("playwright", reason="Install requirements-dev.txt to run browser tests.")
from playwright.sync_api import expect  # noqa: E402

from tests.test_browser import browse, demo_account, website  # noqa: E402, F401
from tests.test_browser_accounts import Site  # noqa: E402
from tests.test_browser_companies import ANA, OWNER, register, serve, service_settings, sign_in  # noqa: E402

CHECK = Path(__file__).with_name("accessibility.js").read_text(encoding="utf-8")
CHECK = CHECK[CHECK.index("() =>"):]
APP = ("overview", "results", "review", "outreach", "campaigns", "accounts", "signals", "monitoring", "company", "agents", "agents/new", "activity", "settings", "audit")


@pytest.fixture(scope="module")
def site(tmp_path_factory):
    for found in serve(tmp_path_factory.mktemp("accessible"), service_settings):
        yield Site(*found)


def problems(page, addresses):
    """What is wrong, each with the first place it was seen."""
    found = {}
    page.emulate_media(reduced_motion="reduce")  # So nothing is half faded in.
    for address in addresses:
        page.goto(address)
        if address.startswith("/app"):
            page.reload()
            expect(page.locator("#main")).to_have_attribute("aria-busy", "false")
        page.locator("h1").first.wait_for()
        for width in (1440, 390):
            page.set_viewport_size({"width": width, "height": 900})
            for problem in page.evaluate(CHECK):
                found.setdefault(problem, f"{address} at {width}")
    return found


def test_the_check_finds_what_it_should(page_of):
    page = page_of("website")
    page.goto("/privacy")
    page.evaluate("""() => { document.querySelector('main').insertAdjacentHTML('beforeend', '<h5>Deep</h5><input><button></button><img src="/favicon.ico">' +
        '<p id="top" style="color:#999">Pale</p><button style="width:10px;height:10px;padding:0;min-height:0">x</button><button>y</button><i tabindex="3" aria-describedby="gone">t</i>') }""")
    text = "\n".join(page.evaluate(CHECK))
    for rule in ("heading skips from h2 to h5", "field without a label", "control without a name", "image without a description", "repeated id: top",
                 "contrast 2.85", "smaller than 24 pixels", "its own tab order", "names nothing (gone)"):
        assert rule in text, rule


@pytest.fixture
def page_of(request):
    opened = []

    def make(name):
        found = request.getfixturevalue(name)
        opened.append(browse(found.base_url if isinstance(found, Site) else found[0]))
        return next(opened[-1])

    yield make
    for item in opened:
        next(item, None)


def test_the_app_with_work_in_it(page_of, request):
    account = demo_account(request.getfixturevalue("website"), "Accessible", 3)
    page = page_of("website")
    assert problems(page, ["/", "/security", "/privacy", *("/app#" + name for name in APP), "/app#account/" + account["id"],
                           "/app#campaigns/new"]) == {}


def test_the_service_for_companies(page_of, site):
    page = page_of("site")
    assert problems(page, ["/", "/register", "/signin", "/terms", "/privacy"]) == {}
    register(page, site, ANA, "Acme", "acme.example")
    expect(page.locator("#main")).to_have_attribute("aria-busy", "false")
    assert problems(page, ["/app", "/app#team", "/app#audit", "/app#me", "/app#settings", "/app#company"]) == {}
    page.context.clear_cookies()
    sign_in(page, site, OWNER)
    page.locator('[data-testid="company-row"] a').first.wait_for()
    detail = page.locator('[data-testid="company-row"] a').first.get_attribute("href")
    assert problems(page, ["/app#companies", "/app" + detail]) == {}
