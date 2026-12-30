"""Agents, grounds, marks and contacts, used the way a person would."""

import re

import pytest

pytest.importorskip("playwright", reason="Install requirements-dev.txt to run browser tests.")
from playwright.sync_api import expect  # noqa: E402

from tests.test_browser import browse, screenshot, serve  # noqa: E402


@pytest.fixture(scope="module")
def site(tmp_path_factory):
    yield from serve(tmp_path_factory.mktemp("agents"), {})


@pytest.fixture(scope="module")
def public_site(tmp_path_factory):
    yield from serve(tmp_path_factory.mktemp("agents-public"), {"SIGNALOPS_PUBLIC": "1", "SIGNALOPS_HASH_SALT": "browser-test"})


@pytest.fixture
def page(site):
    yield from browse(site[0])


@pytest.fixture
def public_page(public_site):
    yield from browse(public_site[0])


def fits(page):
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), "The page scrolls sideways."


def researched(page):
    """A finished sample campaign, and the id of an account with a signal."""
    http = page.request
    campaign = http.post("/api/campaigns", data={"name": "Agents tour", "mode": "demo", "account_limit": 6}).json()
    http.post(f"/api/campaigns/{campaign['id']}/run")
    for _ in range(100):
        run = next(item for item in http.get("/api/runs").json() if item["campaign_id"] == campaign["id"])
        if run["status"] not in ("queued", "running"):
            break
        page.wait_for_timeout(200)
    accounts = [item for item in http.get("/api/accounts").json() if item["campaign_id"] == campaign["id"]]
    return campaign, next(item for item in accounts if item["strongest_signal"])


def test_make_an_agent_try_it_and_put_it_to_work(page):
    campaign, _ = researched(page)
    page.goto("/app#agents")
    expect(page.get_by_role("heading", name="You have not made an agent yet")).to_be_visible()
    expect(page.get_by_role("table", name="Built-in agents").get_by_test_id("agent-row")).to_have_count(8)
    expect(page.get_by_test_id("source-row").filter(has_text="LinkedIn")).to_contain_text("Never read")
    screenshot(page, "agents-empty.png")

    page.get_by_role("link", name="New agent").click()
    page.get_by_role("button", name="Partnership").click()
    expect(page.get_by_label("Name", exact=True)).to_have_value("Partnership")
    page.get_by_label("Name", exact=True).fill("Gateway talk")
    page.get_by_label("Phrases").fill("gateway*\nplatform*\nAPI*")
    page.get_by_role("button", name="Try it on stored pages").click()
    expect(page.get_by_test_id("trial-match").first).to_be_visible()
    screenshot(page, "agent-form.png")
    page.get_by_role("button", name="Save agent").click()
    expect(page.get_by_role("heading", name="Gateway talk")).to_be_visible()
    expect(page.get_by_text("It is in no campaign yet, so it does nothing.")).to_be_visible()

    page.goto("/app#campaigns")
    section = page.get_by_test_id("campaign").filter(has_text=campaign["name"]).first
    section.get_by_role("button", name="Choose agents").click()
    page.get_by_role("dialog").get_by_label(re.compile("Gateway talk")).check()
    screenshot(page, "agents-choose.png")
    page.get_by_role("button", name="Save agents").click()
    expect(section).to_contain_text("Your agents: Gateway talk.")
    page.request.post(f"/api/campaigns/{campaign['id']}/run")

    page.goto("/app#agents")
    page.reload()
    row = page.get_by_test_id("agent-row").filter(has_text="Gateway talk")
    expect(row).to_contain_text("6 turns", timeout=30000)  # The page catches up by itself when the run ends.
    expect(row).to_contain_text(re.compile(r"Found something in \d of 6"))
    screenshot(page, "agents.png")
    row.get_by_role("link", name="Gateway talk").click()
    expect(page.get_by_test_id("agent-turn")).to_have_count(6)
    screenshot(page, "agent.png")
    page.get_by_role("button", name="Pause").click()
    expect(page.get_by_text("Paused, so it is left out of runs.")).to_be_visible()
    page.get_by_role("link", name="Edit").click()
    page.get_by_label("Points").fill("3")
    page.get_by_role("button", name="Save changes").click()
    expect(page.get_by_text(re.compile("^2, changed"))).to_be_visible()

    page.set_viewport_size({"width": 390, "height": 844})
    for address, name in (("#agents", "agents"), ("#agents/new", "agent-form"), ("#agents/signals", "agent")):
        page.goto("/app" + address)
        expect(page.locator("#main h1")).to_be_visible()
        page.wait_for_timeout(300)
        fits(page)
        screenshot(page, name + "-phone.png")

    page.set_viewport_size({"width": 1440, "height": 1000})
    page.goto("/app#agents")
    page.get_by_role("link", name="Gateway talk").click()
    page.get_by_role("button", name="Delete").click()
    page.get_by_role("button", name="Delete agent").click()
    expect(page.get_by_role("heading", name="You have not made an agent yet")).to_be_visible()


def test_an_account_shows_the_grounds_and_takes_marks_and_contacts(page):
    _, account = researched(page)
    page.goto(f"/app#account/{account['id']}")
    expect(page.locator(".fact-row mark.mark-src").first).to_be_visible()
    expect(page.get_by_text("Labelled in the sample data").first).to_be_visible()

    mark = page.get_by_test_id("verdict").first
    mark.get_by_role("button", name="Wrong").click()
    expect(page.get_by_text("Marked wrong. From the next run it is left out").first).to_be_visible()
    screenshot(page, "account-grounds.png")
    page.get_by_role("button", name="Take the mark back").click()
    expect(page.get_by_role("button", name="Take the mark back")).to_have_count(0)

    page.get_by_role("button", name="Find contacts").click()
    person = page.get_by_test_id("contact").first
    expect(person).to_be_visible()
    expect(page.get_by_text("These people are simulated.")).to_be_visible()
    person.get_by_role("button", name="Choose").click()
    expect(page.get_by_test_id("contact").first).to_contain_text("Chosen")
    screenshot(page, "account-contacts.png")

    before = page.get_by_test_id("contact").count()
    page.get_by_test_id("contact").first.get_by_role("button", name="Do not contact").click()
    page.get_by_role("dialog").get_by_role("button", name="Do not contact").click()
    expect(page.get_by_test_id("contact")).to_have_count(before - 1)

    page.set_viewport_size({"width": 390, "height": 844})
    page.wait_for_timeout(200)
    fits(page)
    screenshot(page, "account-phone.png")

    page.set_viewport_size({"width": 1440, "height": 1000})
    page.goto("/app#settings")
    expect(page.get_by_test_id("suppressed")).to_have_count(1)
    expect(page.get_by_label("Hunter API key")).to_be_visible()
    screenshot(page, "settings-contacts.png")
    page.get_by_role("button", name="Take off").click()
    expect(page.get_by_test_id("suppressed")).to_have_count(0)


def test_the_keyboard_keeps_its_place(page):
    _, account = researched(page)
    page.goto(f"/app#account/{account['id']}")
    page.get_by_test_id("verdict").first.get_by_role("button", name="Wrong").press("Enter")
    expect(page.get_by_role("button", name="Take the mark back")).to_be_focused()
    page.keyboard.press("Enter")
    expect(page.get_by_test_id("verdict").first.get_by_role("button", name="Right")).to_be_focused()

    page.get_by_role("button", name="Find contacts").press("Enter")
    expect(page.get_by_role("button", name="Search again")).to_be_focused()
    page.get_by_test_id("contact").first.get_by_role("button", name="Choose").press("Enter")
    expect(page.get_by_role("button", name="Undo choice")).to_be_focused()
    page.get_by_test_id("contact").first.get_by_role("button", name="Remove").press("Enter")
    expect(page.get_by_role("heading", name="Who to talk to")).to_be_focused()
    page.get_by_test_id("contact").first.get_by_role("button", name="Do not contact").press("Enter")
    page.keyboard.press("Escape")
    expect(page.get_by_test_id("contact").first.get_by_role("button", name="Do not contact")).to_be_focused()
    page.keyboard.press("Enter")
    page.get_by_role("dialog").get_by_role("button", name="Do not contact").press("Enter")
    expect(page.get_by_role("heading", name="Who to talk to")).to_be_focused()

    page.goto("/app#settings")
    page.reload()
    box = page.get_by_label("Address or domain")
    for said in ("Added to do not contact.", "keyboard.example was already on the list."):
        box.fill("keyboard.example")
        box.press("Enter")
        expect(page.get_by_text(said)).to_be_visible()
        expect(page.get_by_role("button", name="Add", exact=True)).to_be_focused()
    page.get_by_role("button", name="Take off").first.press("Enter")
    expect(page.get_by_role("heading", name="Do not contact")).to_be_focused()
    page.get_by_role("button", name="Take off").first.press("Enter")
    expect(page.get_by_test_id("suppressed")).to_have_count(0)

    made = page.request.post("/api/scouts", data=SCOUT).json()
    page.goto("/app#agents/" + made["id"])
    page.get_by_role("button", name="Pause").press("Enter")
    expect(page.get_by_role("button", name="Resume")).to_be_focused()
    page.goto("/app#campaigns")
    page.get_by_role("button", name="Choose agents").first.press("Enter")
    page.get_by_role("dialog").get_by_role("button", name="Save agents").press("Enter")
    expect(page.get_by_role("button", name="Choose agents").first).to_be_focused()
    page.request.delete("/api/scouts/" + made["id"])


SCOUT = {"name": "Keyboard", "looks_for": "Something to find", "phrases": ["gateway*"], "topic": "gateway work", "why_it_matters": "They may care", "points": 5}


def test_what_was_marked_wrong_is_named_and_the_page_says_so(page):
    campaign, _ = researched(page)
    # The sample's second run adds a page to some companies. This one gets nothing new.
    account = next(item for item in page.request.get("/api/accounts").json() if item["campaign_id"] == campaign["id"] and item["name"] == "Cirrus Foundry")
    url = f"/api/accounts/{account['id']}"
    signals = page.request.get(url).json()["signals"]
    for signal in signals:
        page.request.put(f"{url}/signals/{signal['id']}/verdict", data={"verdict": "wrong"})
    page.request.post(f"/api/campaigns/{campaign['id']}/run")
    for _ in range(100):
        if page.request.get("/api/runs").json()[0]["status"] not in ("queued", "running"):
            break
        page.wait_for_timeout(200)
    assert page.request.get(url).json()["signals"] == []
    page.goto(f"/app#account/{account['id']}")
    expect(page.get_by_role("heading", name="No signal is claimed.")).to_be_visible()
    expect(page.get_by_text("No signal traces to a source")).to_have_count(0)
    page.get_by_role("button", name=f"Allow “{signals[0]['category']}” again").press("Enter")
    expect(page.get_by_role("button", name=f"Allow “{signals[0]['category']}” again")).to_have_count(0)
    expect(page.get_by_role("heading", name="Why now")).to_be_focused()


def test_refused_agents_are_explained_and_five_is_the_limit(page):
    made = [page.request.post("/api/scouts", data={**SCOUT, "name": f"Agent {index}"}).json()["id"] for index in range(6)]
    page.goto("/app#agents/new")
    page.get_by_role("button", name="Partnership").click()
    for phrases, said in ((" \n ", "Enter at least one phrase."), ("partner*\nab", "“ab” is too short."), ("x" * 61, "is too long. Shorten it to 60 characters.")):
        page.get_by_label("Phrases").fill(phrases)
        page.get_by_role("button", name="Save agent").click()
        expect(page.locator("#scout-error")).to_contain_text(said)
    page.goto("/app#campaigns/new")
    boxes = page.locator('.agent-checks input[type="checkbox"]')
    for index in range(5):
        boxes.nth(index).check()
    expect(boxes.nth(5)).to_be_disabled()
    boxes.nth(0).uncheck()
    expect(boxes.nth(5)).to_be_enabled()
    for key in made:
        page.request.delete("/api/scouts/" + key)


def test_long_words_never_push_a_page_sideways(page):
    campaign, account = researched(page)
    made = page.request.post("/api/scouts", data={**SCOUT, "name": "N" * 60, "looks_for": "L" * 300, "why_it_matters": "W" * 300, "topic": "gateway " + "t" * 50}).json()
    page.request.put(f"/api/campaigns/{campaign['id']}/agents", data={"agents": [made["id"]]})
    page.request.post(f"/api/campaigns/{campaign['id']}/run")
    for _ in range(100):
        if page.request.get("/api/runs").json()[0]["status"] not in ("queued", "running"):
            break
        page.wait_for_timeout(200)
    address = "a" * 60 + "@" + "b" * 60 + ".example"

    def nameless(route):
        body = route.fetch().json()
        for contact in body["contacts"]:
            contact.update(first_name="", last_name="", email=address)
        route.fulfill(json=body)
    page.request.post(f"/api/accounts/{account['id']}/contacts/find")
    page.route("**/contacts", nameless)
    for width in (390, 1440):
        page.set_viewport_size({"width": width, "height": 900})
        for place in ("agents", "agents/" + made["id"], f"agents/{made['id']}?edit=1", "campaigns", "campaigns/new", "activity", "signals", "accounts", "overview", "account/" + account["id"]):
            page.goto("/app#" + place)
            page.reload()
            expect(page.locator("#main h1")).to_be_visible()
            page.wait_for_timeout(200)
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), (width, place)
        expect(page.get_by_test_id("contact").first).to_contain_text(address)
        screenshot(page, f"long-contacts-{width}.png")
        page.goto("/app#campaigns")
        page.get_by_test_id("campaign").filter(has_text=re.compile("N{60}")).first.get_by_role("button", name="Change").click()
        assert page.evaluate("(() => { const d = document.querySelector('dialog'); return d.scrollWidth <= d.clientWidth; })()"), width
        screenshot(page, f"long-choose-{width}.png")
        page.keyboard.press("Escape")
    page.request.delete("/api/scouts/" + made["id"])


def test_a_search_someone_else_made_is_shown_instead_of_a_dead_end(page):
    _, account = researched(page)
    page.goto(f"/app#account/{account['id']}")
    expect(page.get_by_role("button", name="Find contacts")).to_be_visible()
    page.request.post(f"/api/accounts/{account['id']}/contacts/find")  # In another tab.
    page.route("**/contacts/find", lambda route: route.fulfill(status=409, json={"detail": "Contacts for this account were searched on 2026-12-25."}))
    page.get_by_role("button", name="Find contacts").click()
    expect(page.get_by_test_id("contact").first).to_be_visible()
    expect(page.get_by_role("button", name="Search again")).to_be_visible()


def test_words_from_an_agent_are_never_run_as_code(page):
    trap = '<img src=x onerror="window.hit=1">'
    made = page.request.post("/api/scouts", data={
        "name": "Trap " + trap, "looks_for": trap + " in text", "phrases": [trap], "topic": "a " + trap, "why_it_matters": trap + " here", "points": 5})
    assert made.status == 201
    for address in ("#agents", "#agents/" + made.json()["id"], "#agents/" + made.json()["id"] + "?edit=1", "#campaigns/new"):
        page.goto("/app" + address)
        expect(page.locator("#main h1")).to_be_visible()
        page.wait_for_timeout(200)
        assert page.evaluate("window.hit") is None and page.locator("#main img").count() == 0
    page.request.delete("/api/scouts/" + made.json()["id"])


def test_the_public_demo_does_not_let_a_visitor_mark_the_shared_sample(public_page):
    page = public_page
    accounts = page.request.get("/api/accounts").json()
    account = next(item for item in accounts if item["strongest_signal"])
    page.goto(f"/app#account/{account['id']}")
    expect(page.get_by_role("heading", name="Why now")).to_be_visible()
    expect(page.get_by_test_id("verdict")).to_have_count(0)
    page.goto("/app#agents")
    expect(page.get_by_role("table", name="Built-in agents")).to_be_visible()
    page.goto("/app#settings")
    expect(page.get_by_role("heading", name="Integrations")).to_be_visible()
    expect(page.get_by_role("heading", name="Do not contact")).to_have_count(0)


def test_a_demo_visitor_reviews_a_copy_of_their_own(public_page):
    page = public_page
    page.goto("/app#review")
    expect(page.get_by_text("Every visitor sees this sample")).to_be_visible()
    expect(page.get_by_role("button", name=re.compile("approve", re.I))).to_have_count(0)
    account = next(item for item in page.request.get("/api/accounts").json() if item["strongest_signal"])
    page.goto(f"/app#outreach/{account['id']}")
    expect(page.get_by_text("Every visitor sees this sample")).to_be_visible()
    expect(page.locator("[contenteditable]")).to_have_count(0)
    expect(page.get_by_role("button", name="Write it again")).to_have_count(0)
    screenshot(page, "shared-studio.png")
    page.goto("/app#review")
    screenshot(page, "shared-review.png")
    page.set_viewport_size({"width": 390, "height": 844})
    page.wait_for_timeout(200)
    fits(page)
    screenshot(page, "shared-review-phone.png")
    page.set_viewport_size({"width": 1440, "height": 1000})
    page.get_by_role("button", name="Make my own copy").click()
    copy = page.get_by_test_id("campaign").filter(has_text="My sample companies")
    expect(copy.get_by_role("button", name="Review drafts")).to_be_visible(timeout=30000)
    page.goto("/app#review")
    page.reload()
    expect(page.get_by_text("Every visitor sees this sample")).to_have_count(0)
    page.get_by_role("button", name="Approve and next").click()
    expect(page.get_by_text(re.compile("^Approved: "))).to_be_visible()


def test_an_edit_shows_what_it_does_to_past_marks(page):
    http = page.request
    made = http.post("/api/scouts", data={"name": "Request routing", "looks_for": "Work on routing model requests.", "topic": "model routing work",
                                          "phrases": ["routing model requests"], "why_it_matters": "Routing needs a gateway."}).json()
    campaign, _ = researched(page)
    http.put(f"/api/campaigns/{campaign['id']}/agents", data={"agents": [made["id"]]})
    page.goto(f"/app#agents/{made['id']}?edit=1")
    page.get_by_role("button", name="Try it on stored pages").click()
    expect(page.get_by_text("Nobody has marked a sentence this agent found.")).to_be_visible()

    run = http.post(f"/api/campaigns/{campaign['id']}/run").json()
    account = signal = None
    for _ in range(100):
        if next(item for item in http.get("/api/runs").json() if item["id"] == run["id"])["status"] not in ("queued", "running"):
            break
        page.wait_for_timeout(200)
    for item in http.get(f"/api/accounts?campaign_id={campaign['id']}").json():
        account = http.get(f"/api/accounts/{item['id']}").json()
        signal = next((found for found in account["signals"] if found["agent_id"] == made["id"]), None)
        if signal:
            break
    http.put(f"/api/accounts/{account['id']}/signals/{signal['id']}/verdict", data={"verdict": "right"})

    page.get_by_role("button", name="Try it on stored pages").click()
    expect(page.get_by_test_id("mark-score")).to_contain_text("it finds 1 of 1 marked right.")
    expect(page.get_by_test_id("mark-problem")).to_have_count(0)
    page.get_by_label("Phrases").fill("zeppelin")
    page.get_by_role("button", name="Try it on stored pages").click()
    expect(page.get_by_test_id("mark-score")).to_contain_text("it finds 0 of 1 marked right. The saved version finds 1 of 1 marked right.")
    expect(page.get_by_test_id("mark-problem")).to_contain_text("No phrase matches it. The saved version finds it.")
    screenshot(page, "agent-marks.png")
    page.set_viewport_size({"width": 390, "height": 844})
    page.wait_for_timeout(200)
    fits(page)
    page.get_by_test_id("mark-score").scroll_into_view_if_needed()
    screenshot(page, "agent-marks-phone.png")
