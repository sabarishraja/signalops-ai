"""The guided tour of the sample, taken the way a visitor would."""

import re
from pathlib import Path

import pytest

pytest.importorskip("playwright", reason="Install requirements-dev.txt to run browser tests.")
from playwright.sync_api import expect  # noqa: E402

from tests.test_browser import browse, public_website, screenshot, website  # noqa: E402, F401
from tests.test_browser_accounts import Site, no_overflow  # noqa: E402
from tests.test_browser_companies import ANA, register, serve, service_settings  # noqa: E402

CHECK = Path(__file__).with_name("accessibility.js").read_text(encoding="utf-8")
CHECK = CHECK[CHECK.index("() =>"):]
# Title, the page it opens, and a word that the part it points at contains.
STEPS = [
    ("Start with a reason to write", "account", "announced the launch"),
    ("Check every line of the email", "outreach", "Seller claim"),
    ("No reason, no message", "review", "Buying signals found"),
    ("A person decides", "review", "Make my own copy"),
]


@pytest.fixture
def page(public_website):  # noqa: F811
    yield from browse(public_website[0])


@pytest.fixture
def own_visitor(tmp_path):
    """Alone on a demo of their own, because a copy changes what a visitor sees from then on."""
    for base_url, _ in serve(tmp_path, {"SIGNALOPS_PUBLIC": "1", "SIGNALOPS_HASH_SALT": "tour"}):
        yield from browse(base_url)


@pytest.fixture
def own_page(website):  # noqa: F811
    yield from browse(website[0])


@pytest.fixture(scope="module")
def service(tmp_path_factory):
    for found in serve(tmp_path_factory.mktemp("tour"), service_settings):
        yield Site(*found)


@pytest.fixture
def service_page(service):
    yield from browse(service.base_url)


def tour(page):
    return page.get_by_role("region", name="Guided tour")


def on_step(page, number):
    """The step is on screen, points at the right part, and its title has the focus."""
    title, address, words = STEPS[number - 1]
    expect(tour(page).get_by_role("heading")).to_have_text(f"{number} of 4 {title}")
    expect(page.locator("body")).to_have_attribute("data-page", address)
    expect(page.locator(".tour-target")).to_have_count(1)
    expect(page.locator(".tour-target")).to_contain_text(words)
    expect(page.locator("#tour-title")).to_be_focused()
    expect(page).to_have_url(re.compile(rf"/app\?tour={number}#"))


def step(page, name):
    tour(page).get_by_role("button", name=name, exact=True).click()


def test_from_the_front_page_to_the_end(page):
    page.goto("/")
    page.get_by_role("link", name="Take the one-minute tour").click()
    for number in range(1, 5):
        on_step(page, number)
        if number < 4:
            step(page, "Next")
    step(page, "Back")
    on_step(page, 3)
    step(page, "Next")
    on_step(page, 4)
    step(page, "Finish")
    expect(tour(page)).to_be_hidden()
    expect(page.locator(".tour-target")).to_have_count(0)
    expect(page).to_have_url(re.compile(r"/app#review$"))


def test_the_address_holds_the_step(page):
    page.goto("/app?tour=3")
    on_step(page, 3)
    page.reload()
    on_step(page, 3)
    step(page, "Next")
    on_step(page, 4)
    page.go_back()  # Both steps are on one page.
    on_step(page, 3)
    page.go_forward()
    on_step(page, 4)
    for odd in ("", "0", "9", "1.5", "x"):
        page.goto("/app?tour=" + odd)
        expect(tour(page).get_by_role("heading")).to_have_text("1 of 4 " + STEPS[0][0])


def test_it_waits_while_someone_looks_around(page):
    page.goto("/app?tour=2")
    on_step(page, 2)
    page.get_by_role("navigation", name="Main navigation").get_by_role("link", name="Accounts").click()
    expect(tour(page)).to_contain_text("The tour waits here")
    expect(page.locator(".tour-target")).to_have_count(0)
    step(page, "Back to the tour")
    on_step(page, 2)
    step(page, "End tour")
    expect(tour(page)).to_be_hidden()
    page.reload()
    expect(page.locator("#main")).to_have_attribute("aria-busy", "false")
    expect(tour(page)).to_be_hidden()


def test_leaving_the_last_step_ends_it(page):
    page.goto("/app?tour=4")
    on_step(page, 4)
    page.get_by_role("navigation", name="Main navigation").get_by_role("link", name="Agents").click()
    expect(page.locator("body")).to_have_attribute("data-page", "agents")
    expect(tour(page)).to_be_hidden()
    expect(page).to_have_url(re.compile(r"/app#agents$"))


def test_the_bar_covers_nothing_it_explains(page):
    page.emulate_media(reduced_motion="reduce")
    for width, height in ((1440, 900), (390, 844)):
        page.set_viewport_size({"width": width, "height": height})
        for number in range(1, 5):
            page.goto(f"/app?tour={number}")
            page.reload()
            on_step(page, number)
            bar = tour(page).bounding_box()
            target = page.locator(".tour-target").bounding_box()
            assert abs(bar["y"] + bar["height"] - height) < 1, "the bar is at the foot"
            assert target["y"] >= 56 and target["y"] + min(target["height"], 80) <= bar["y"], (width, number, target, bar)
            actions = page.locator("#main .action-bar")
            if actions.count():
                found = actions.bounding_box()
                assert found["y"] + found["height"] <= bar["y"] + 1, (width, number, found, bar)
            no_overflow(page)
            assert page.evaluate(CHECK) == [], (width, number)
            screenshot(page, f"tour-{number}-{width}.png")


def own_copy(page):
    """Make a copy from the page on screen, and wait until its drafts are there."""
    page.locator("#main").get_by_role("button", name="Make my own copy").click()
    expect(page.locator("body")).to_have_attribute("data-page", "campaigns")


def ready(page):
    expect(page.locator("#main")).to_contain_text("drafts", timeout=20000)
    expect(page.locator(".progress")).to_have_count(0, timeout=20000)


def account_in(page):
    return re.search(r"#(?:account|outreach)/([^?]+)", page.url).group(1)


def test_it_survives_making_a_copy(own_visitor):
    page = own_visitor
    page.goto("/app")
    page.get_by_role("link", name="Take the one-minute tour").click()
    on_step(page, 1)
    sample = account_in(page)
    for number in (2, 3, 4):
        step(page, "Next")
        on_step(page, number)
    step(page, "Back")
    step(page, "Back")
    on_step(page, 2)
    own_copy(page)
    step(page, "Back to the tour")  # Too early: the copy may not have a draft yet, and the tour must not vanish.
    expect(tour(page)).to_be_visible()
    page.goto("/app#campaigns")
    ready(page)
    page.goto("/app?tour=1#account/" + sample)  # An address from before the copy, or from someone else.
    on_step(page, 1)
    assert account_in(page) != sample
    step(page, "Next")
    on_step(page, 2)
    step(page, "Next")
    on_step(page, 3)
    step(page, "Next")
    expect(page.locator(".tour-target")).to_contain_text("Approve and next")  # Their own copy can be approved.
    expect(tour(page)).to_contain_text("approve the draft or change it")
    page.go_back()
    on_step(page, 3)
    page.go_forward()
    page.locator("#main").get_by_role("button", name="Approve and next").click()
    expect(tour(page)).to_contain_text("That is the whole tour")
    step(page, "Finish")
    expect(tour(page)).to_be_hidden()


def test_back_after_the_copy_shows_the_copy(own_visitor):
    page = own_visitor
    page.goto("/app?tour=3")
    on_step(page, 3)
    step(page, "Next")
    on_step(page, 4)
    own_copy(page)
    expect(tour(page)).to_be_hidden()
    ready(page)
    page.go_back()
    expect(tour(page)).to_contain_text("approve the draft or change it")
    expect(page.locator(".tour-target")).to_contain_text("Approve and next")
    page.go_back()
    on_step(page, 3)


def test_a_copy_half_made_does_not_confuse_it(own_visitor):
    """During a run only some companies have drafts, so the steps cannot be counted yet."""
    page = own_visitor
    page.goto("/app?tour=4")
    on_step(page, 4)
    review = page.request.get("/api/review").json()
    runs = page.request.get("/api/runs").json()
    assert runs and any(not account["signals"] for account in review)
    page.route("**/api/review", lambda route: route.fulfill(json=[account for account in review if account["signals"]]))
    page.route("**/api/runs", lambda route: route.fulfill(json=[runs[0] | {"status": "running"}, *runs[1:]]))
    page.reload()
    expect(tour(page)).to_contain_text("waiting for a draft")
    page.unroute("**/api/review")
    page.unroute("**/api/runs")
    page.reload()
    on_step(page, 4)


def test_with_no_email_waiting_it_says_so(own_visitor):
    page = own_visitor
    page.route("**/api/review", lambda route: route.fulfill(body="[]", content_type="application/json"))
    page.goto("/app?tour=1")
    expect(tour(page)).to_contain_text("waiting for a draft")
    step(page, "Try again")
    expect(tour(page)).to_contain_text("waiting for a draft")
    page.unroute("**/api/review")
    page.reload()
    on_step(page, 1)


def test_another_draft_on_the_same_page_is_not_the_step(page):
    page.goto("/app?tour=3")
    on_step(page, 3)
    page.locator(".queue").get_by_role("button", name=re.compile("Harbor Ledger")).click()
    expect(tour(page)).to_contain_text("The tour waits here")
    step(page, "Back to the tour")
    on_step(page, 3)
    page.goto("/app?tour=2")
    on_step(page, 2)
    page.get_by_role("tab", name="Objection handling").click()
    expect(tour(page)).to_contain_text("The tour waits here")
    step(page, "Back to the tour")
    on_step(page, 2)


def test_messages_sit_above_both_bars(page):
    page.add_init_script("navigator.clipboard.writeText = async () => {}")  # Each browser guards the real one its own way.
    for width, height in ((1440, 900), (900, 800), (390, 844)):
        page.set_viewport_size({"width": width, "height": height})
        page.goto("/app?tour=2")
        page.reload()
        on_step(page, 2)
        page.locator("#main").get_by_role("button", name="Copy text").click()
        message = page.locator(".toast").first.bounding_box()
        assert message["y"] + message["height"] <= tour(page).bounding_box()["y"], width


def test_a_line_without_a_source_is_explained(own_page):
    review = own_page.request.get("/api/review").json()
    email = next(draft for account in review if account["signals"] for draft in account["drafts"] if draft["channel"] == "email")
    saved = own_page.request.patch("/api/drafts/" + email["id"], data={"body": email["body"] + "\n\nYour team tripled revenue last year."})
    assert saved.ok
    own_page.goto("/app?tour=2")
    expect(tour(own_page)).to_contain_text("Nothing backs a line with a red wave under it")
    expect(own_page.locator(".tour-target")).to_contain_text("No source")


def test_outside_the_demo_it_is_not_offered_but_a_link_works(own_page):
    own_page.goto("/app")
    expect(own_page.locator("#main")).to_have_attribute("aria-busy", "false")
    expect(own_page.get_by_role("link", name="Take the one-minute tour")).to_have_count(0)
    own_page.goto("/app?tour=1")
    expect(tour(own_page).get_by_role("heading")).to_have_text("1 of 4 " + STEPS[0][0])


def test_a_company_never_sees_it(service, service_page):
    page = service_page
    register(page, service, ANA, "Acme", "acme.example")
    page.goto("/app?tour=1")
    expect(page.locator("#main")).to_have_attribute("aria-busy", "false")
    expect(tour(page)).to_be_hidden()
    expect(page).to_have_url(re.compile(r"/app$"))
