import re



def test_front_page_and_app_routes(client):
    home = client.get("/")
    assert home.status_code == 200
    assert "Every line in your outreach traces to a source" in home.text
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
        dev.overall.precision, holdout.overall.precision, dev.overall.recall, holdout.overall.recall, lines.accuracy,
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
