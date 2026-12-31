"""The landing page's motion: it must explain, never hide anything, and stop when nobody watches."""

import pytest

pytest.importorskip("playwright", reason="Install requirements-dev.txt to run browser tests.")

from playwright.sync_api import expect  # noqa: E402

from tests.test_browser import browse, serve  # noqa: E402


@pytest.fixture(scope="module")
def site(tmp_path_factory):
    yield from serve(tmp_path_factory.mktemp("home"), {})


@pytest.fixture
def page(site):
    yield from browse(site[0])


def read_step(page, number, at):
    page.evaluate("""([number, at]) => {
      const box = document.querySelectorAll('#story .steps > li')[number - 1].getBoundingClientRect();
      scrollTo({ top: scrollY + box.top + box.height / 2 - innerHeight * at, behavior: 'instant' });
    }""", [number, at])


def test_supported_lines_get_a_thread_and_the_other_finds_nothing(page):
    page.goto("/")
    expect(page.locator(".fact.tied")).to_have_count(2, timeout=8000)
    page.get_by_role("button", name="Look for a source").click()
    expect(page.locator("#verdict")).to_contain_text("The stored page says nothing about a Series C")
    expect(page.locator("#verdict")).to_contain_text("Neither source mentions a Series C", timeout=8000)


def test_the_loose_end_can_be_dragged_to_a_source_and_is_refused(page):
    page.goto("/")
    expect(page.locator(".fact.tied")).to_have_count(2, timeout=8000)
    page.wait_for_timeout(1500)  # The loose thread reaches out, then falls.
    end, paper = page.locator(".grab").bounding_box(), page.locator('[data-paper="profile"]').bounding_box()
    page.mouse.move(end["x"] + end["width"] / 2, end["y"] + end["height"] / 2)
    page.mouse.down()
    page.mouse.move(paper["x"] + 60, paper["y"] + 60, steps=8)
    page.mouse.up()
    expect(page.locator("#verdict")).to_have_text("Your profile says nothing about a Series C.")


def test_the_threads_come_to_rest(page):
    """An animation nobody caused must end, or it drains batteries."""
    page.goto("/")
    expect(page.locator(".fact.tied")).to_have_count(2, timeout=8000)
    drawn = "[...document.querySelectorAll('.threads .core')].map(item => item.getAttribute('d')).join()"
    for _ in range(40):
        before = page.evaluate(drawn)
        page.wait_for_timeout(300)
        if page.evaluate(drawn) == before:
            break
    page.wait_for_timeout(500)
    before = page.evaluate(drawn)
    page.evaluate("""() => { window.frames_asked = 0; const ask = window.requestAnimationFrame;
      window.requestAnimationFrame = run => { window.frames_asked++; return ask(run); }; }""")
    page.wait_for_timeout(500)
    assert page.evaluate(drawn) == before and page.evaluate("window.frames_asked") == 0


@pytest.mark.parametrize("width, height, at", [(1280, 900, 0.51), (390, 844, 0.72)])
def test_the_sheet_follows_the_step_being_read_and_rewinds(page, width, height, at):
    page.set_viewport_size({"width": width, "height": height})
    page.goto("/")
    for number in (1, 2, 3, 4, 5, 2):
        read_step(page, number, at)
        expect(page.locator("#stage")).to_have_attribute("data-step", str(number))
        expect(page.locator("#stage")).to_be_in_viewport(ratio=0.9)


@pytest.mark.parametrize("width", [320, 360, 390, 1280])
def test_nothing_on_the_sheet_is_cut_off_or_covered(page, width):
    page.set_viewport_size({"width": width, "height": 800})
    page.emulate_media(reduced_motion="reduce")
    page.goto("/")
    for number in range(1, 6):
        page.evaluate("step => document.getElementById('stage').dataset.step = step", number)
        page.wait_for_timeout(60)
        clash = page.evaluate("""() => {
          const sheet = document.querySelector('.sheet').getBoundingClientRect();
          const seen = [...document.querySelectorAll('.other, .key, .score, .mail li, .press')].filter(item => {
            for (let at = item; at.id !== 'stage'; at = at.parentElement) if (getComputedStyle(at).opacity === '0') return false;
            return true;
          }).map(item => { const range = document.createRange(); range.selectNodeContents(item); return [item.className || item.textContent.trim(), item.matches('.press') ? item.getBoundingClientRect() : range.getBoundingClientRect()]; });
          const cut = seen.filter(([, box]) => box.bottom > sheet.bottom || box.right > sheet.right + 1).map(([name]) => 'cut off: ' + name);
          for (let a = 0; a < seen.length; a++) for (let b = a + 1; b < seen.length; b++) {
            const one = seen[a][1], two = seen[b][1];
            if (Math.min(one.bottom, two.bottom) - Math.max(one.top, two.top) > 1) cut.push('overlap: ' + seen[a][0] + ' / ' + seen[b][0]);
          }
          return cut;
        }""")
        assert clash == [], (width, number, clash)


def test_with_reduced_motion_everything_is_there_at_once(page):
    page.emulate_media(reduced_motion="reduce")
    page.goto("/")
    expect(page.locator(".threads .core")).to_have_count(3)
    assert page.locator(".board.waiting").count() == 0
    size = "getComputedStyle(document.getElementById('fact-page')).backgroundSize"
    assert page.evaluate(size) == "100% 100%"
    page.get_by_role("button", name="Look for a source").click()
    expect(page.locator("#verdict")).to_contain_text("Neither source mentions a Series C", timeout=8000)


def test_the_page_reads_whole_without_scripts(site):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_context(java_script_enabled=False).new_page()
        page.goto(site[0])
        for text in ("Nothing backs it. Fix it, or confirm it yourself.", "Your team approves one draft at a time."):
            expect(page.get_by_text(text)).to_be_visible()
        expect(page.locator("#look")).to_be_hidden()  # It would do nothing.
        browser.close()


@pytest.mark.parametrize("width", [390, 1280])
def test_a_visitor_can_have_their_own_line_checked(page, width):
    page.set_viewport_size({"width": width, "height": 860})
    page.goto("/")
    expect(page.locator(".fact.tied")).to_have_count(2, timeout=8000)
    for line, label, said in (
        ("Your AI agents triage support conversations.", "Source", "The stored page backs it."),
        ("<img src=x onerror=alert(1)> You hired forty engineers.", "No source", "Neither source backs it"),
        ("How do you track model usage today?", "Question", "needs no source"),
        ("New AI workloads may create routing gaps.", "Seller claim", "marked as your claim"),
    ):
        page.get_by_label("Now write a line about Aster Relay yourself").fill(line)
        page.keyboard.press("Enter")
        expect(page.locator("#verdict")).to_contain_text(said, timeout=8000)
        expect(page.locator("#own-chip")).to_have_text(label)
        expect(page.locator("#own-text")).to_have_text(line)  # As text, never as markup.
        expect(page.get_by_role("button", name="Check it")).not_to_have_attribute("aria-disabled", "true")


def test_a_checker_that_does_not_answer_says_so_and_can_be_tried_again(page):
    page.goto("/")
    page.route("**/api/try-line", lambda route: route.abort())
    page.get_by_role("button", name="an invention").click()
    expect(page.locator("#verdict")).to_have_text("The checker did not answer. Try again.")
    page.unroute("**/api/try-line")
    page.get_by_role("button", name="a fact").click()
    expect(page.locator("#own-chip")).to_have_text("Source", timeout=8000)


def test_the_guiding_thread_follows_the_reader_and_then_rests(page):
    page.set_viewport_size({"width": 1440, "height": 900})
    page.goto("/")
    knots = page.locator(".guide .knot.tied")
    expect(page.locator(".guide .knot")).to_have_count(5)
    expect(knots).to_have_count(0)
    page.evaluate("document.getElementById('accuracy').scrollIntoView({ behavior: 'instant' })")
    expect(knots).to_have_count(4)
    expect(page.locator(".nav nav a[aria-current]")).to_have_text("Accuracy")
    page.evaluate("scrollTo({ top: document.documentElement.scrollHeight, behavior: 'instant' })")
    expect(knots).to_have_count(5)
    page.evaluate("scrollTo({ top: 0, behavior: 'instant' })")
    expect(knots).to_have_count(0)
    page.set_viewport_size({"width": 1000, "height": 900})
    expect(page.locator(".guide path")).to_have_count(0)  # No margin to run in.


def test_with_reduced_motion_the_guide_and_the_squares_are_already_there(page):
    page.set_viewport_size({"width": 1440, "height": 900})
    page.emulate_media(reduced_motion="reduce")
    page.goto("/")
    expect(page.locator(".guide .knot.tied")).to_have_count(5)
    expect(page.locator(".tally.waiting")).to_have_count(0)


def test_the_squares_show_real_examples(page):
    page.goto("/")
    page.get_by_role("button", name="Show one it missed").click()
    expect(page.locator(".squares .missed.shown")).to_have_count(1)
    first = page.locator("#example").inner_text()
    page.get_by_role("button", name="Show one it missed").click()
    expect(page.locator("#example")).not_to_have_text(first)
    page.get_by_role("button", name="Show one it got wrong").click()
    expect(page.locator(".squares .wrong.shown")).to_have_count(1)
    expect(page.locator(".squares .shown")).to_have_count(1)
