"""Real pages are long. The proof beside a line must be the sentence it rests on, not the whole page."""

import pytest

pytest.importorskip("playwright", reason="Install requirements-dev.txt to run browser tests.")

from tests.test_browser import browse, serve  # noqa: E402


@pytest.fixture(scope="module")
def site(tmp_path_factory):
    yield from serve(tmp_path_factory.mktemp("quotes"), {})


@pytest.fixture
def page(site):
    yield from browse(site[0])


def quote(page, excerpt, ground=None):
    page.goto("/app")
    return page.evaluate("""async ([excerpt, ground]) => {
      const { quoted } = await import('/static/lines.js');
      const box = document.createElement('div');
      box.innerHTML = quoted({ signals: ground ? [{ grounds: [{ evidence_id: 'e1', quote: ground }] }] : [] }, { id: 'e1', excerpt });
      return { text: box.textContent, marked: box.querySelector('mark')?.textContent ?? '', tags: box.querySelectorAll('b').length };
    }""", [excerpt, ground])


def test_a_long_page_shows_the_sentence_that_counts(page):
    ground = "Tidewell moved its <b>services</b> to Kubernetes"
    shown = quote(page, "Earlier words here. " * 40 + ground + ". " + "Later words here. " * 40, ground)
    assert shown["marked"] == ground and shown["tags"] == 0
    assert len(shown["text"]) < 420 and shown["text"].startswith("…") and shown["text"].endswith("…")


def test_a_short_page_is_shown_whole(page):
    shown = quote(page, "Tidewell launched an API. It is new.", "Tidewell launched an API")
    assert shown["text"] == "Tidewell launched an API. It is new." and shown["marked"] == "Tidewell launched an API"


def test_a_long_page_without_a_signal_or_with_a_long_sentence_is_cut(page):
    assert len(quote(page, "Plain words here. " * 80)["text"]) < 420
    long = "word " * 200 + "end"
    shown = quote(page, "Before it. " + long + ". After it.", long)
    assert shown["marked"] and len(shown["text"]) < 460
