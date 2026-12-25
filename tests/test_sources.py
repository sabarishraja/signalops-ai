"""Where agents look: job boards, agents' own searches, LinkedIn, and the record of each place tried. Nothing here uses a network."""

import json

import pytest

from signalops import agents, jobs, providers, sources
from signalops.models import Account, Evidence, Scout

HOME = "https://acme.example/"
GREENHOUSE = "https://boards-api.greenhouse.io/v1/boards/acme/jobs"
LEVER = "https://api.lever.co/v0/postings/acme?mode=json&limit=100"
ASHBY = "https://api.ashbyhq.com/posting-api/job-board/Acme%20Inc"
TEXT = "<p>Acme builds logistics software for shipping teams in many countries around the world.</p>"


def account(domain="acme.example", **extra):
    return Account(
        id="acc", campaign_id="c", name=extra.pop("name", "Acme"), domain=domain, industry="Unknown", description="d", mode="live",
        created_at="2026-12-01", updated_at="2026-12-01", geography="Unknown", size="Unknown", discovery_reason="r", origin="o",
        urls=extra.pop("urls", []), **extra)


def scout(**extra):
    values = {"id": "s1", "name": "Returns watcher", "looks_for": "Work on returns", "phrases": ["returns", "refund flow", "reverse logistics", "fourth"],
              "topic": "returns work", "why_it_matters": "It matters.", "created_at": "2026-12-01", "updated_at": "2026-12-01"}
    return Scout(**(values | extra))


def link(url, text="Jobs"):
    return f'<a href="{url}">{text}</a>'


def greenhouse(*titles, **extra):
    return {"jobs": [{"id": number, "title": title, "updated_at": "2026-12-01T00:00:00Z", "location": {"name": "Austin"},
                      "absolute_url": f"https://boards.greenhouse.io/acme/jobs/{number}", **extra}
                     for number, title in enumerate(titles, 1)]}


@pytest.fixture
def web(monkeypatch):
    """The internet: address to page text, JSON data, a status, or an error. Anything else is a 404. Returns what was asked for."""
    pages, asked = {}, []

    def get(url, content_types, deadline):
        asked.append(url)
        answer = pages.get(url, 404)
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, int):
            return answer, None, ""
        return 200, None, answer if isinstance(answer, str) else json.dumps(answer)

    monkeypatch.setattr(providers, "_get_once", get)
    monkeypatch.setattr(providers, "_provider_post", lambda *args, **kwargs: pytest.fail("A paid provider was called"))
    pages["asked"] = asked
    return pages


def look(target, *scouts, key=None):
    found, notes = providers.LiveResearch(key).research(target, scouts)
    return [item for item in found if item.source_type == "Job posting"], found, notes


def seen(target, kind):
    return [(visit.outcome, visit.detail) for visit in target.visits if visit.kind == kind]


# ---- Job boards ----------------------------------------------------------------------------------

def test_greenhouse_roles_become_evidence_without_a_date(web):
    web[HOME] = TEXT + link("https://boards.greenhouse.io/acme/jobs/7")
    web[GREENHOUSE] = greenhouse("Office Manager", "Senior AI Engineer", "Platform Engineer", "Machine Learning Engineer")
    target = account()
    roles, found, notes = look(target)
    assert [item.title for item in roles] == ["Careers · Senior AI Engineer", "Careers · Platform Engineer"]  # One for each reason first.
    first = roles[0]
    assert first.excerpt == "Open role: Senior AI Engineer. Location: Austin."
    assert (first.url, first.origin, first.published_at) == ("https://boards.greenhouse.io/acme/jobs/2", "Public job board (Greenhouse)", None)
    assert seen(target, "jobs") == [("read", "Read 4 open roles. Kept 2.")]
    assert notes == [] and len(found) == 3
    target.evidence = found
    assert {"AI engineering hiring", "Platform engineering hiring"} <= {signal.category for signal in agents.detect_signals(target)}


def test_lever_and_its_european_host(web):
    row = {"id": "a", "text": "Sr. Machine Learning Engineer", "hostedUrl": "https://jobs.lever.co/acme/a", "createdAt": 1,
           "categories": {"location": "Berlin", "team": "Data"}}
    web[HOME] = TEXT + link("https://jobs.lever.co/acme")
    web[LEVER] = [row]
    roles, _, _ = look(account())
    assert roles[0].excerpt == "Open role: Sr Machine Learning Engineer. Team: Data. Location: Berlin." and roles[0].published_at is None
    web[HOME] = TEXT + link("https://jobs.eu.lever.co/acme")
    web["https://api.eu.lever.co/v0/postings/acme?mode=json&limit=100"] = [row | {"hostedUrl": "https://jobs.eu.lever.co/acme/a"}] * 100
    target = account()
    assert look(target)[0][0].url == "https://jobs.eu.lever.co/acme/a"
    assert seen(target, "jobs") == [("read", "Read the first 100 open roles. Kept 1.")]


def test_ashby_keeps_its_publication_date_and_skips_unlisted_roles(web):
    web[HOME] = TEXT + link("https://jobs.ashbyhq.com/Acme%20Inc")
    base = {"location": "Remote", "department": "Engineering", "isListed": True, "publishedAt": "2026-11-20T10:00:00.000+00:00"}
    web[ASHBY] = {"jobs": [
        base | {"title": "AI Engineer", "jobUrl": "https://jobs.ashbyhq.com/Acme%20Inc/1", "isListed": False},
        base | {"title": "Platform Engineer", "jobUrl": "https://jobs.ashbyhq.com/Acme%20Inc/2"},
    ]}
    target = account()
    roles, _, _ = look(target)
    assert [(item.title, item.published_at) for item in roles] == [("Careers · Platform Engineer", "2026-11-20")]
    assert "Team: Engineering." in roles[0].excerpt and seen(target, "jobs") == [("read", "Read 1 open role. Kept 1.")]


@pytest.mark.parametrize("url, page", [
    ("https://boards.greenhouse.io/embed/job_board?for=acme", "https://boards.greenhouse.io/acme"),
    ("https://job-boards.greenhouse.io/acme/jobs/1", "https://job-boards.greenhouse.io/acme"),
    ("https://boards.greenhouse.io/embed/job_board/js?for=acme", "https://boards.greenhouse.io/acme"),
    ("https://jobs.ashbyhq.com/Acme%20Inc/abc", "https://jobs.ashbyhq.com/Acme%20Inc"),
    ("https://boards.greenhouse.io/", None), ("https://boards.greenhouse.io/embed/job_board", None),
    ("https://jobs.lever.co/..%2F..%2Fadmin", None), ("https://jobs.lever.co/a%3Fb", None), ("https://jobs.ashbyhq.com/" + "a" * 200, None),
    ("https://boards.greenhouse.io.evil.example/acme", None), ("javascript:boards.greenhouse.io/acme", None), ("https://[bad", None),
])
def test_board_addresses(url, page):
    board = jobs.board_of(url)
    assert (board.page if board else None) == page


def test_one_careers_page_is_followed_even_when_it_is_only_a_script(web):
    web[HOME] = TEXT + link("/careers/teams/data") + link("/careers") + link("https://other.example/careers")
    web[HOME + "careers"] = '<script src="https://boards.greenhouse.io/embed/job_board/js?for=acme"></script>'
    web[GREENHOUSE] = greenhouse("AI Engineer")
    target = account()
    assert len(look(target)[0]) == 1
    assert seen(target, "jobs") == [("read", "Careers page. It links to a Greenhouse job board."), ("read", "Read 1 open role. Kept 1.")]
    assert [url for url in web["asked"] if "careers" in url] == [HOME + "careers"]


def test_a_missing_board_and_a_missing_careers_page(web):
    web[HOME] = TEXT + link("/careers")
    web[HOME + "careers"] = TEXT
    target = account()
    look(target)
    assert seen(target, "jobs") == [("nothing", "The careers page links to no job board that can be read.")]
    web[HOME + "careers"] = 500
    look(target)
    assert seen(target, "jobs") == [("failed", "The public source returned HTTP 500.")]
    web[HOME] = TEXT
    look(target)
    assert seen(target, "jobs") == []


def test_a_board_named_like_the_company_wins(web):
    links = ["https://jobs.lever.co/customer", "https://jobs.lever.co/acme-inc"]
    assert jobs.pick_board("acme.example", links).token == "acme-inc"
    assert jobs.pick_board("acme.example", links[:1]).token == "customer"


@pytest.mark.parametrize("answer, reason", [
    ('{"jobs": [{"title": "AI Eng', "cut off"), ("[" * 100_000, "cut off"), ({"jobs": "none"}, "unknown format"), ([], "unknown format"),
    (404, "HTTP 404"), (302, "HTTP 302"), (providers.ProviderError("The public source timed out."), "timed out"),
], ids=["cut", "deep", "no list", "wrong type", "missing", "moved", "slow"])
def test_a_failing_job_board_never_fails_the_research(web, answer, reason):
    web[HOME] = TEXT + link("https://boards.greenhouse.io/acme")
    web[GREENHOUSE] = answer
    target = account()
    roles, found, notes = look(target)
    assert roles == [] and len(found) == 1 and notes == []
    [(outcome, detail)] = seen(target, "jobs")
    assert outcome == "failed" and reason in detail


def test_hostile_values_from_a_board(web):
    good = "https://boards.greenhouse.io/acme/jobs/"
    web[HOME] = TEXT + link("https://boards.greenhouse.io/acme")
    web[GREENHOUSE] = {"jobs": [
        None, 7, [], {"title": None}, {"title": 5, "absolute_url": good},
        {"title": "AI Engineer", "absolute_url": "javascript:alert(1)"},
        {"title": "AI Engineer", "absolute_url": "https://evil.example/1"},
        {"title": "AI Engineer", "absolute_url": "http://boards.greenhouse.io/acme/jobs/1"},
        {"title": "AI Engineer", "absolute_url": {"a": 1}},
        {"title": "<img src=x onerror=alert(1)>AI Engineer\n\u202e<b>now</b>", "absolute_url": good + "8", "location": "Austin"},
        {"title": "Platform Engineer " + "x" * 100_000, "absolute_url": "https://careers.acme.example/9", "location": {"name": ["a"]}},
    ]}
    target = account()
    roles, _, _ = look(target)
    assert {item.url for item in roles} == {good + "8", "https://careers.acme.example/9"}
    by_url = {item.url: item for item in roles}
    assert by_url[good + "8"].excerpt == "Open role: AI Engineer now."
    assert all(len(item.excerpt) < 200 and len(item.title) < 200 for item in roles)


@pytest.mark.parametrize("title", [
    "Account Executive, AI", "Sales Engineer, AI", "AI Solutions Architect", "Developer Advocate, AI", "Technical Recruiter, AI Engineers",
    "Product Marketing Manager, Machine Learning", "Software Engineer, Billing",
])
def test_titles_that_are_not_engineering_hiring(web, title):
    web[HOME] = TEXT + link("https://boards.greenhouse.io/acme")
    web[GREENHOUSE] = greenhouse(*[title] * 34)
    target = account()
    assert look(target)[0] == []
    assert seen(target, "jobs") == [("nothing", "Read 34 open roles. None matched.")]


def test_a_role_an_agent_asked_about_comes_first_and_is_not_read_as_engineering(web):
    web[HOME] = TEXT + link("https://boards.greenhouse.io/acme")
    web[GREENHOUSE] = greenhouse("AI Engineer", "Platform Engineer", "Account Executive, AI")
    asks = scout(phrases=["account  executive"])
    target = account()
    roles, _, _ = look(target, asks)
    assert [item.title for item in roles] == ["Careers · Account Executive, AI", "Careers · AI Engineer"]
    target.evidence = roles[:1]
    assert agents.detect_signals(target) == []
    assert "Account Executive" not in str(look(account(), asks.model_copy(update={"sources": ["news"]}))[0])


def test_roles_and_their_ids_do_not_change_between_runs(web):
    web[HOME] = TEXT + link("https://boards.greenhouse.io/acme")
    web[GREENHOUSE] = greenhouse("AI Engineer", "Platform Engineer", "ML Engineer")
    first = [(item.id, item.excerpt) for item in look(account())[0]]
    web[GREENHOUSE]["jobs"].reverse()
    assert [(item.id, item.excerpt) for item in look(account())[0]] == first


def test_a_job_board_alone_is_a_success_and_never_pushes_out_a_page(web, monkeypatch):
    web[HOME] = link("https://boards.greenhouse.io/acme")
    web[GREENHOUSE] = greenhouse("AI Engineer", "Platform Engineer")
    target = account()
    roles, found, _ = look(target)
    assert roles == found and len(found) == 2
    assert seen(target, "company") == [("nothing", "The public source contained no usable text.")]
    pages = [HOME + str(number) for number in range(3)]
    for number, url in enumerate(pages):
        web[url] = TEXT.replace("many", str(number)) + link("https://boards.greenhouse.io/acme")
    hits = [providers.SearchHit(f"https://news.example/{number}", "Acme", f"Acme story {number}") for number in range(4)]
    live = providers.LiveResearch("key")
    monkeypatch.setattr(live, "search_hits", lambda query, *args, **kwargs: hits if "announces" in query else [])
    found, _ = live.research(account(urls=pages))
    assert [item.source_type for item in found] == ["Public webpage"] * 3 + ["News coverage"] * 2 + ["Job posting"] * 2


# ---- What is refused -----------------------------------------------------------------------------

@pytest.mark.parametrize("url", [
    "https://www.linkedin.com/company/acme", "http://LINKEDIN.com./in/someone", "https://uk.linkedin.com/x", "https://lnkd.in/abc",
])
def test_linkedin_is_never_requested(web, url):
    target = account(urls=[url])
    with pytest.raises(providers.ProviderError, match="LinkedIn"):
        look(target)
    assert web["asked"] == [] and [visit.outcome for visit in target.visits] == ["refused"]
    for companies, urls in (([], [url]), ([url], []), ([url.split("://")[1]], [])):
        with pytest.raises(providers.SourceRefused, match="LinkedIn"):
            providers.validate_inputs(companies, urls)


def test_linkedin_as_the_account_or_in_the_news(web, monkeypatch):
    target = account(domain="linkedin.com")
    with pytest.raises(providers.SourceRefused):
        look(target, key="key")  # The paid provider would fail the test.
    assert [visit.outcome for visit in target.visits] == ["refused"]
    hit = providers.SearchHit("https://www.linkedin.com/posts/1", "Acme", "Acme launched AI agents.")
    assert not providers.LiveResearch.covers("acme.example", "Acme", hit)
    providers.validate_inputs(["LinkedIn", "notlinkedin.com"], ["https://linkedin.com.example/"])


def test_robots_rules_are_a_refusal_and_are_not_worked_around(web, monkeypatch):
    web[HOME + "robots.txt"] = "User-agent: *\nDisallow: /"
    live = providers.LiveResearch("key")
    monkeypatch.setattr(live, "search_hits", lambda *args, **kwargs: [])
    monkeypatch.setattr(live, "extract", lambda urls: pytest.fail("A refused page was read another way"))
    target = account()
    with pytest.raises(providers.ProviderError, match="robots"):
        live.research(target)
    assert seen(target, "company")[0][0] == "refused" and HOME not in web["asked"]


def test_a_nonpublic_address_is_a_refusal(monkeypatch):
    monkeypatch.setattr(providers.socket, "getaddrinfo", lambda host, port, **kwargs: [(2, 1, 6, "", ("10.0.0.7", port))])
    target = account()
    with pytest.raises(providers.ProviderError):
        look(target)
    assert [visit.outcome for visit in target.visits] == ["refused"]


def test_a_page_read_through_the_search_provider_says_so(web, monkeypatch):
    web[HOME] = 403
    live = providers.LiveResearch("key")
    monkeypatch.setattr(live, "search_hits", lambda *args, **kwargs: [])
    monkeypatch.setattr(live, "extract", lambda urls: {HOME.rstrip("/"): "Acme launched AI agents."})
    target = account()
    found, _ = live.research(target)
    assert [item.excerpt for item in found] == ["Acme launched AI agents."]
    [(outcome, detail)] = seen(target, "company")
    assert outcome == "read" and "through the search provider" in detail and "HTTP 403" in detail
    assert seen(target, "news") == [("nothing", "News search. No results.")]


def test_a_malformed_link_does_not_stop_the_page(web):
    web[HOME] = TEXT + link("http://[")
    assert len(look(account())[1]) == 1


# ---- Agents' own searches ------------------------------------------------------------------------

def test_agents_search_once_each_up_to_five(web, monkeypatch):
    web[HOME] = TEXT
    queries = []

    def search(query, limit, topic="general", days=None):
        if "announces" in query or query.startswith("site:"):
            return []
        queries.append((query, limit, topic, days))
        number = len(queries)
        if number == 2:
            raise providers.ProviderError("Search provider rate limit reached.")
        return [
            providers.SearchHit("https://acme.example/own", "Acme", "Acme's own page."),
            providers.SearchHit("https://news.example/other", "Someone else", "Another company."),
            providers.SearchHit("https://news.example/same", "Acme returns", "Acme changed its returns."),
            providers.SearchHit(f"https://news.example/{number}", "Acme again", f"Acme story {number}."),
        ]

    live = providers.LiveResearch("key")
    monkeypatch.setattr(live, "search_hits", search)
    target = account()
    team = [scout(id=f"s{number}", name=f"Agent {number}", search=True) for number in range(7)]
    found, notes = live.research(target, [scout(id="quiet"), *team])
    assert queries == [("Acme returns refund flow reverse logistics", 3, "news", 365)] * 5 and notes == []
    news = [item for item in found if item.source_type == "News coverage"]
    assert [item.url.rsplit("/", 1)[1] for item in news] == ["same", "3", "4", "5"]
    assert [outcome for outcome, _ in seen(target, "news")] == ["nothing", "read", "failed", "read", "read", "read"]
    assert "Agent 1" in seen(target, "news")[2][1]


def test_agents_do_not_search_without_a_key(web):
    web[HOME] = TEXT
    target = account()
    look(target, scout(search=True))
    assert seen(target, "news") == []


# ---- Sample data, kinds and the catalog ----------------------------------------------------------

def test_sample_visits_are_simulated_and_start_again_each_time(web):
    demo = providers.DemoResearch()
    rows = [(row, account(domain=row["domain"], name=row["name"])) for row in demo.fixtures]
    for _, target in rows:
        for _ in range(2):
            found, _ = demo.research(target)
        assert [visit.url for visit in target.visits] == [item.url for item in found]
        assert all(visit.outcome == "read" and "Simulated" in visit.detail for visit in target.visits)
    assert "jobs" in {visit.kind for _, target in rows for visit in target.visits}
    unknown = account(visits=rows[0][1].visits)
    demo.research(unknown)
    assert unknown.visits == [] and web["asked"] == []


@pytest.mark.parametrize("source_type, kind", [
    ("job posting", "jobs"), ("Job posting", "jobs"), ("News coverage", "news"), ("Public webpage", "company"), ("announcement", "company"),
    ("engineering blog", "company"), ("documentation", "company"), ("press release", "company"), ("company website", "company"), ("other", "company"),
])
def test_kinds(source_type, kind):
    assert sources.kind_of(Evidence(id="a", title="t", url=HOME, excerpt="e", retrieved_at="", source_type=source_type, origin="o")) == kind


def test_the_catalog_says_what_is_on():
    def status(*keys):
        return {row["key"]: row["status"] for row in sources.catalog(*keys)}

    off, on = status(False, False, False), status(True, True, True)
    assert off["linkedin"] == on["linkedin"] == "never" and off["job_boards"] == "on"
    changed = {key for key in on if on[key] != off[key]}
    assert changed == {"news_search", "hunter_discover", "hunter_contacts"} and all(on[key] == "on" for key in changed)
    for row in sources.catalog(False, False, False):
        assert set(row) == {"key", "name", "reads", "how", "status", "note"} and all(row.values())


def test_no_linkedin_excerpt_is_taken_from_any_search(monkeypatch):
    monkeypatch.setattr(providers, "_provider_post", lambda *args, **kwargs: {"results": [
        {"url": "https://www.linkedin.com/posts/acme", "title": "Acme", "content": "Acme launched a gateway."},
        {"url": "https://news.example.com/acme", "title": "Acme", "content": "Acme launched a gateway."}]})
    assert [hit.url for hit in providers.LiveResearch("key").search_hits("acme", 5)] == ["https://news.example.com/acme"]


def test_a_star_in_an_agents_phrase_matches_job_titles():
    from signalops.jobs import Role, choose
    from signalops.models import Scout
    from signalops.scouts import TEMPLATES

    sales = Scout(**TEMPLATES[3].model_dump(), id="s", created_at="x", updated_at="x")
    [(role, _)] = choose([Role("Senior Account Executives, EMEA", "https://jobs.example/1"), Role("Chef", "https://jobs.example/2")], [sales])
    assert role.url.endswith("/1")
