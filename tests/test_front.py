import re

import pytest


def test_front_page_and_app_routes(client):
    home = client.get("/")
    assert home.status_code == 200
    assert "Know what backs every line before you send it" in home.text
    assert 'href="/app"' in home.text
    app = client.get("/app")
    assert app.status_code == 200 and 'id="main"' in app.text
    for page in (home.text, app.text):
        external = set(re.findall(r'(?:src|href)="(https?://[^"]+)"', page))
        assert external <= {"https://signalops.sabarishraja.com/", "https://www.linkedin.com/in/sabarishraja03",
                            "https://github.com/sabarishraja/signalops-ai",
                            "https://github.com/sabarishraja/signalops-ai/blob/main/docs/case-study.md"}, external


def main_of(page):
    return page[page.index("<main"):page.index("</main>")]


@pytest.mark.parametrize("public", [False, True])
def test_without_company_registration_the_page_sells_the_product_and_keeps_the_sample_for_last(make_client, public):
    http, _ = make_client(public_mode=public)
    with http:
        page = http.get("/").text
    before, last = page.split('<section id="sample"')
    assert 'href="/app' not in before and "/register" not in page and "/signin" not in page
    assert "demo" not in re.sub(r"<!--.*?-->", "", page).lower()
    assert before.index('id="setup"') < before.index('id="how"') < before.index('id="controls"') < before.index('id="accuracy"') < before.index('id="about"')
    assert "<section" not in last and 'href="/app"' in last and 'href="/app?tour=1"' in last and "fictional" in last
    hero = main_of(page).split("</section>")[0]
    assert re.search(r'class="btn primary" href="([^"]+)"', hero).group(1) == "#how"
    # What only a server with company accounts has is never shown as part of this site.
    controls = " ".join(before.split('id="controls"')[1].split("</section>")[0].split())
    assert "This site is not open for company registration" in controls
    assert "HubSpot" not in page and "ingle sign-on" not in page and "every week" not in page


def test_the_service_leads_with_registration_and_has_no_sample(service):
    page = service.get("/").text
    assert re.findall(r'class="btn[^"]*" href="([^"]+)"', main_of(page)) == ["/register", "/signin", "/register"]
    assert 'id="sample"' not in page and 'href="/app' not in page and 'id="about"' not in page
    assert "demo" not in re.sub(r"<!--.*?-->", "", page).lower() and "not open for company registration" not in page
    for section in ("setup", "how", "controls", "accuracy"):
        assert f'<section id="{section}"' in page


@pytest.mark.parametrize("mode", ["client", "service"])
def test_front_page_is_whole_in_both_modes(request, mode):
    """Cutting the other mode's blocks must leave no marker, no dead jump link and no repeated id."""
    page = request.getfixturevalue(mode).get("/").text
    ids = re.findall(r'\sid="([^"]+)"', page)
    assert f"<!--{'demo' if mode == 'service' else 'service'}-->" not in page and "\u2014" not in page
    assert len(ids) == len(set(ids)) and set(re.findall(r'href="#([^"]+)"', page)) <= set(ids)
    assert page.count("<section") == page.count("</section>") and page.count("<div") == page.count("</div>")


def test_front_page_numbers_match_the_evals(client):
    """The published table is recomputed from the eval sets, so it cannot drift from them."""
    from pathlib import Path

    from signalops import evals

    holdout = evals.evaluate_signals(evals.load_signal_cases(Path(evals.CASES) / "holdout.json"))
    dev = evals.evaluate_signals(evals.load_signal_cases())
    lines = evals.evaluate_lines(evals.load_line_cases())
    text = client.get("/").text
    row = re.compile(r"<td>(\d+)%</td>")
    shown = [int(value) for value in row.findall(text)]
    expected = [round(100 * value) for value in (
        holdout.overall.precision, dev.overall.precision, holdout.overall.recall, dev.overall.recall, lines.accuracy,
    )]
    assert shown == expected, (shown, expected)


def test_front_page_assets_are_served(client):
    for path in ("/static/home.css", "/static/tokens.css", "/static/fonts/schibstedgrotesk.woff2"):
        assert client.get(path).status_code == 200, path


def test_front_page_has_link_preview_tags(client):
    text = client.get("/").text
    for tag in ('property="og:title"', 'property="og:description"', 'name="twitter:card" content="summary_large_image"'):
        assert tag in text, tag
    image = re.search(r'property="og:image" content="https://signalops\.sabarishraja\.com(/[^"]+)"', text)
    assert image, "og:image must be an absolute URL on the public domain"
    served = client.get(image.group(1))
    assert served.status_code == 200 and served.headers["content-type"] == "image/png"
    assert client.get("/favicon.ico").status_code == 200


def test_trust_pages_are_linked_and_honest(client):
    """Buyers look for these. They must not claim a certification or a feature we do not have."""
    home = client.get("/").text
    for path in ("/security", "/privacy"):
        assert f'href="{path}"' in home, path
        page = client.get(path)
        assert page.status_code == 200
        assert "Not affiliated with Kong" in page.text
        assert set(re.findall(r'(?:src|href)="(https?://[^"]+)"', page.text)) <= {
            "https://github.com/sabarishraja/signalops-ai", "https://github.com/sabarishraja/signalops-ai/issues"}
    security = " ".join(client.get("/security").text.split())
    assert "SignalOps has no SOC 2 report" in security
    assert "no outside penetration test" in security


def test_the_privacy_page_matches_the_code():
    from pathlib import Path

    from signalops import accounts

    text = " ".join(Path("web/privacy.html").read_text(encoding="utf-8").split())
    assert f"{accounts.SESSION_LIFETIME.days} days" in text
    assert "signalops_session" in text and "signalops_workspace" in text
    assert "signalops_sso" in text and "10 minutes" in text  # sso.STATE_LIFETIME
    assert "24 hours" in text  # public.cleanup


def test_the_accuracy_squares_are_the_unseen_results(client):
    """Every square, and the sentence behind it, is recomputed from the unseen set."""
    from html import unescape
    from pathlib import Path

    from signalops import agents, evals

    cases = {case["id"]: case for case in evals.load_signal_cases(Path(evals.CASES) / "holdout.json")}
    result = evals.evaluate_signals(list(cases.values()))
    expected = [("wrong", *item) for item in result.false_alarms] + [("missed", *item) for item in result.misses]
    expected += [("found", name, key) for name, case in cases.items() for key in case["expected"] if (name, key) not in result.misses]
    page = client.get("/").text
    shown = [tuple(map(unescape, item)) for item in re.findall(r'<i class="(\w+)" data-signal="([^"]*)" data-text="([^"]*)"', page)]
    assert sorted(shown) == sorted((kind, agents.RULES[key].label, cases[name]["excerpt"]) for kind, name, key in expected)
    score = result.overall
    for text in (f"It flagged {score.tp + score.fp}.", f"{score.tp + score.fn} were there.", f"{score.tp} were real", f"found {score.tp},",
                 f"{score.fp} flagged but wrong, {score.tp} found, {score.fn} missed"):
        assert text in page, text


def test_a_shared_link_to_the_tour_shows_a_card(make_client):
    http, _ = make_client(public_mode=True)
    with http:
        text = http.get("/app?tour=1").text
        for tag in ("og:title", "og:description", "og:image:alt"):
            assert re.search(rf'property="{tag}" content="[^"]{{20,}}"', text), tag
        assert 'property="og:url" content="https://signalops.sabarishraja.com/app?tour=1"' in text
        image = re.search(r'property="og:image" content="https://signalops\.sabarishraja\.com(/[^"]+)"', text).group(1)
        picture = http.get(image)
        assert picture.headers["content-type"] == "image/png"
        assert (int.from_bytes(picture.content[16:20], "big"), int.from_bytes(picture.content[20:24], "big")) == (1200, 630)
        assert len(picture.content) < 300_000


def test_a_server_for_companies_shows_no_demo_card(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient

    from tests.people import ORIGIN, service_env

    service_env(monkeypatch, tmp_path)
    from signalops.main import app

    with TestClient(app, base_url=ORIGIN) as http:
        text = http.get("/app").text
    assert "og:" not in text and "<!--demo" not in text and 'id="main"' in text
