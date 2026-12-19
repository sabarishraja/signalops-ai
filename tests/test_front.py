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
        assert external <= {"https://github.com/sabarishraja/signalops-ai",
                            "https://github.com/sabarishraja/signalops-ai/blob/main/docs/case-study.md"}, external


def test_front_page_numbers_match_the_evals(client):
    text = client.get("/").text
    for number in ("100%", "77%", "94%", "73%", "65%"):
        assert number in text


def test_front_page_assets_are_served(client):
    for path in ("/static/home.css", "/static/tokens.css", "/static/fonts/schibstedgrotesk.woff2"):
        assert client.get(path).status_code == 200, path
