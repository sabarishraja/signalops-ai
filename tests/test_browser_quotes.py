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
      box.innerHTML = quoted({ id: 'e1', excerpt }, ground);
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


def test_each_line_shows_its_own_sentence_of_a_shared_page(page):
    """One page can hold two signals. The proof of one must never stand beside a line about the other."""
    page.goto("/app")
    filler = "Other words fill this page. " * 20
    ai, move, plain = "Tidewell is scaling generative AI across its support desk", "Tidewell moved its services to Kubernetes", "Four hundred clinics use the booking calendar daily"
    shown = page.evaluate("""([excerpt, ai, move]) => import('/static/lines.js').then(({ lineTable }) => {
      const signal = (category, text) => ({ category, evidence_ids: ['e1'], grounds: [{ evidence_id: 'e1', quote: text }] });
      const account = { id: 'a', name: 'Tidewell', mode: 'live', evidence: [{ id: 'e1', title: 'Page', url: '', excerpt }], signals: [signal('AI', ai), signal('Move', move)] };
      const lines = [['I saw your Kubernetes adoption.', 'Move'], ['I saw your work on AI.', 'AI'], ['Clinics use your booking calendar daily.', 'Page'], ['Your Kubernetes adoption stands out.', 'Move']]
        .map(([text, note]) => ({ text, kind: 'evidence', evidence_id: 'e1', note }));
      const box = document.createElement('div');
      box.innerHTML = lineTable(account, { body: lines.map(line => line.text).join(' '), review: { lines } });
      return [...box.querySelectorAll('.line-backing')].map(item => [item.querySelector('.line-quote')?.textContent ?? '', item.querySelector('mark')?.textContent ?? '']);
    })""", [f"{filler}{ai}. {filler}{move}. {filler}{plain}. {filler}", ai, move])
    assert [marked for _, marked in shown] == [move, ai, "", ""]
    assert plain in shown[2][0] and shown[3][0] == ""  # Matched by its words, so nothing is marked. The last repeats the first.
