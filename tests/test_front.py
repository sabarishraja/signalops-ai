import re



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
