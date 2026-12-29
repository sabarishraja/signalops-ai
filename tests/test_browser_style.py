"""Writing rules, used the way a person would."""

import re

import pytest

pytest.importorskip("playwright", reason="Install requirements-dev.txt to run browser tests.")
from playwright.sync_api import expect  # noqa: E402

from tests.test_browser import browse, screenshot, serve  # noqa: E402


@pytest.fixture(scope="module")
def site(tmp_path_factory):
    yield from serve(tmp_path_factory.mktemp("style"), {})


@pytest.fixture
def page(site):
    yield from browse(site[0])


def test_a_rule_holds_a_draft_until_it_is_reworded(page):
    page.goto("/app#settings")
    form = page.locator("#writing-rules-form")
    form.get_by_label("Phrases to avoid").fill("open to connecting\n<img src=x onerror=alert(1)>")
    form.get_by_label("Most words in an email or follow-up").fill("120")
    form.get_by_label("No exclamation marks").check()
    form.get_by_role("button", name="Save rules").click()
    expect(page.get_by_text(re.compile(r"Rules saved\. \d+ waiting drafts break one and are held\."))).to_be_visible()
    expect(form.get_by_label("Phrases to avoid")).to_have_value("open to connecting\n<img src=x onerror=alert(1)>")
    expect(form.get_by_label("No exclamation marks")).to_be_checked()
    screenshot(page, "writing-rules.png")
    page.set_viewport_size({"width": 390, "height": 844})
    page.wait_for_timeout(200)
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), "The page scrolls sideways."
    screenshot(page, "writing-rules-phone.png")
    page.set_viewport_size({"width": 1440, "height": 1000})

    page.goto("/app#review")
    page.get_by_role("button", name=re.compile("^LinkedIn")).first.click()
    pane = page.get_by_test_id("review-draft")
    expect(pane.get_by_text("Writing rule: take out “open to connecting”.")).to_be_visible()
    expect(pane.get_by_role("button", name="Approve and next")).to_be_disabled()
    screenshot(page, "writing-rules-held.png")

    pane.get_by_role("link", name="Edit in Studio").click()
    page.locator("[contenteditable]").filter(has_text="Open to connecting?").fill("Can we connect?")
    page.get_by_role("button", name="Save", exact=False).first.click()
    expect(page.get_by_text("Writing rule:")).to_have_count(0)


def test_a_phrase_that_is_too_long_is_explained(page):
    page.goto("/app#settings")
    form = page.locator("#writing-rules-form")
    form.get_by_label("Phrases to avoid").fill("x" * 61)
    form.get_by_role("button", name="Save rules").click()
    expect(page.locator("#writing-rules-error")).to_contain_text("60 characters")
