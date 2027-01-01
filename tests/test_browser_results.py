"""Results, used the way a person would: record what happened, see it counted, clear it."""

import re

import pytest

pytest.importorskip("playwright", reason="Install requirements-dev.txt to run browser tests.")
from playwright.sync_api import expect  # noqa: E402

from signalops.store import Store  # noqa: E402
from tests.test_browser import browse, demo_account, screenshot, serve  # noqa: E402
from tests.test_browser_accessibility import CHECK  # noqa: E402
from tests.test_results import made  # noqa: E402


@pytest.fixture
def site(tmp_path):
    yield from serve(tmp_path, {})


@pytest.fixture
def page(site):
    yield from browse(site[0])


def fits(page):
    for width in (390, 1440):
        page.set_viewport_size({"width": width, "height": 1000})
        page.wait_for_timeout(200)
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), f"The page scrolls sideways at {width}."
        assert page.evaluate(CHECK) == [], width
        yield "phone" if width == 390 else "wide"


def test_record_see_and_clear(site, page):
    account = demo_account(site, "Results")
    studio = f"/app#outreach/{account['id']}?channel=email"
    page.goto("/app#results")
    expect(page.get_by_role("heading", name="No approved messages yet")).to_be_visible()
    page.goto(studio)
    expect(page.get_by_role("button", name=re.compile("Approve"))).to_be_visible()
    expect(page.get_by_role("group", name="What happened")).to_have_count(0)  # Nothing to record before it is approved.
    draft = next(item for item in account["drafts"] if item["channel"] == "email")
    page.request.post(f"/api/drafts/{draft['id']}/approve?accept_unsourced=true")

    page.goto("/app#results")
    page.reload()
    expect(page.get_by_role("heading", name="Nothing recorded yet")).to_be_visible()
    for size in fits(page):
        screenshot(page, f"results-empty-{size}.png")
    page.get_by_role("link", name="Open " + account["name"]).click()
    page.get_by_role("link", name="Email", exact=True).click()
    choices = page.get_by_role("group", name="What happened")
    replied = choices.get_by_role("button", name="Replied")
    replied.focus()
    page.keyboard.press("Enter")
    expect(replied).to_have_attribute("aria-pressed", "true")
    expect(replied).to_be_focused()
    expect(page.locator(".outcome-panel")).to_contain_text("Recorded as “Replied”")
    for size in fits(page):
        page.set_viewport_size({"width": page.viewport_size["width"], "height": 1900})  # The panel is under the draft.
        screenshot(page, f"outcome-{size}.png")

    page.get_by_role("button", name="Undo approval").click()
    expect(page.locator(".outcome-panel")).to_contain_text("The approval was taken back after this was recorded.")
    choices.get_by_role("button", name="Meeting booked").click()
    expect(choices.get_by_role("button", name="Meeting booked")).to_have_attribute("aria-pressed", "true")
    page.get_by_role("link", name="Open account").click()
    expect(page.locator(".draft-list")).to_contain_text("· Meeting booked")

    page.goto("/app#results")
    expect(page.get_by_text("1 message sent, 1 answered, 1 meeting")).to_be_visible()
    expect(page.get_by_text("These companies are simulated")).to_be_visible()
    expect(page.get_by_role("table", name="Results by signal").get_by_role("row")).to_have_count(2)

    page.goto(studio)
    page.locator(".outcome-panel").get_by_role("button", name="Clear").click()
    expect(page.locator(".outcome-panel")).to_have_count(0)
    page.goto("/app#results")
    expect(page.get_by_role("heading", name="No approved messages yet")).to_be_visible()


def test_a_share_needs_twenty_messages(site, page):
    store = Store(site[1])
    signal = "<img src=x onerror=alert(1)> Platform engineering hiring"
    first = made(store, rows=[("replied", "AI product launch", "email")] * 4 + [("meeting", "AI product launch", "email")] + [("sent", "AI product launch", "email")] * 15
                 + [("declined", signal, "linkedin")] + [("sent", signal, "cold_call")] * 18 + [("sent", "", "follow_up")] * 2)
    made(store, rows=[("replied", "Funding", "email")])
    page.goto("/app#results")
    expect(page.get_by_text("42 messages sent, 7 answered, 1 meeting")).to_be_visible()
    rows = page.get_by_role("table", name="Results by signal").get_by_test_id("result-row")
    expect(rows.nth(0)).to_contain_text("25%")
    expect(rows.nth(1)).to_contain_text(signal)
    expect(rows.nth(1)).to_contain_text("Too few to compare")  # 19 of them.
    expect(rows.nth(2)).to_contain_text("No dated signal")
    expect(page.get_by_text("They do not show that the signal caused the reply.")).to_be_visible()
    for size in fits(page):
        screenshot(page, f"results-{size}.png")
    page.get_by_label("Campaign").select_option(first)
    expect(page.get_by_text("41 messages sent, 6 answered, 1 meeting")).to_be_visible()
    expect(page.get_by_label("Campaign")).to_be_focused()


def test_leaving_before_the_answer_arrives_shows_no_error(site, page):
    account = demo_account(site, "Left early")
    drafts = {item["channel"]: item for item in account["drafts"]}
    page.request.post(f"/api/drafts/{drafts['handoff']['id']}/approve?accept_unsourced=true")
    page.goto("/app#results")
    expect(page.get_by_role("heading", name="No approved messages yet")).to_be_visible()  # A handoff is never sent.
    page.request.post(f"/api/drafts/{drafts['email']['id']}/approve?accept_unsourced=true")
    page.goto(f"/app#outreach/{account['id']}?channel=email")
    page.reload()
    held = []
    page.route("**/outcome", lambda route: held.append(route))
    page.route("**/api/results", lambda route: held.append(route))
    page.get_by_role("group", name="What happened").get_by_role("button", name="Replied").click()
    page.get_by_role("navigation", name="Main navigation").get_by_role("link", name="Overview").click()
    page.evaluate("location.hash = 'results'")
    page.wait_for_timeout(300)
    recording, *counting = held
    assert recording.request.url.endswith("/outcome") and counting
    recording.continue_()
    expect(page.locator(".toast")).to_contain_text("Recorded: Replied.")
    expect(page.locator(".toast.error")).to_have_count(0)
    page.unroute("**/api/results")
    for request in counting:
        request.continue_()
    expect(page.get_by_text("1 message sent, 1 answered, 0 meetings")).to_be_visible()
