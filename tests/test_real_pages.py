"""Problems found by researching real companies: old history, plain migration stories, web addresses as names, and markup."""

from datetime import UTC, datetime

import pytest

from signalops import agents, providers
from tests.test_scouts import account_with, source

YEAR = datetime.now(UTC).year


def kinds(text):
    return [signal.category for signal in agents.detect_signals(account_with(source(text)))]


def test_an_event_from_years_ago_is_no_reason_to_write_now():
    old = "Previously, she founded Fernlight, a developer toolkit acquired by Marlowe Systems in 2011."
    assert kinds(old) == []
    [miss] = agents.near_misses(account_with(source(old)))
    assert "2011" in miss.reason


@pytest.mark.parametrize("text", [
    f"Tidewell acquired Fernlight in {YEAR}.", f"Tidewell acquired Fernlight in {YEAR - 1}.",
    f"Founded in 2011, Tidewell acquired Fernlight in {YEAR}.", "Tidewell acquired Fernlight.",
    "Founded in 2011, Tidewell acquired Fernlight.", "Tidewell, a payments company with 2000 employees, acquired Fernlight.",
    f"Tidewell, which entered the market in 2015, acquired Fernlight, its {YEAR} priority.", "Tidewell acquired Fernlight in 2000 cities.",
])
def test_a_recent_or_undated_event_still_counts(text):
    assert kinds(text) == ["Acquisition"]


def test_a_standard_named_after_its_year_is_not_an_old_event():
    assert kinds("Tidewell achieved ISO 27001:2022 certification.") == ["Compliance program"]


@pytest.mark.parametrize("text", [
    "This post explains how we moved the booking monolith from virtual machines to Kubernetes.",
    "Tidewell has migrated its checkout services to Kubernetes.",
    "Moving house: migrating our monolith from EC2 to Kubernetes.",
])
def test_a_finished_or_running_move_to_kubernetes_is_adoption(text):
    assert kinds(text) == ["Kubernetes adoption"]


@pytest.mark.parametrize("text", [
    "Learn how to migrate to Kubernetes in five steps.",
    "Migrating to Kubernetes is hard for most teams.",
    "Tidewell moved from Kubernetes to plain virtual machines.",
    "Tidewell might have moved its services to Kubernetes.",
    "She moved from sales to Kubernetes consulting.",
    "We moved our talk about networking to Kubernetes Day.",
])
def test_advice_and_moves_away_are_not(text):
    assert kinds(text) == []


@pytest.mark.parametrize("domain, titles, name", [
    ("ibm.com", ["API Agent now generally available | IBM"], "IBM"),
    ("miro.com", ["Moving the heart of Miro", "AI Workspace | Miro"], "Miro"),
    ("fernlight.example", ["Welcome to our site"], "fernlight.example"),
    ("fernlight.example", ["fernlight docs"], "fernlight.example"),
    ("tide-well.example", ["News | Tidewell"], "Tidewell"),
])
def test_a_company_is_called_what_its_own_pages_call_it(domain, titles, name):
    pages = [source("Nothing to see here.", f"e{index}") for index, _ in enumerate(titles)]
    for page, title in zip(pages, titles, strict=True):
        page.title, page.url = title, f"https://{domain}/{page.id}"
    assert providers.company_name(domain, pages) == name


def test_news_about_a_company_does_not_name_it():
    page = source("x")
    page.title, page.url = "FERNLIGHT in trouble", "https://news.example/story"
    assert providers.company_name("fernlight.example", [page]) == "fernlight.example"


def test_a_description_holding_markup_is_read_as_text():
    parser = providers.PageText()
    parser.feed('<head><meta name="description" content="&lt;a href=&quot;https://x.example&quot;&gt;Ana&lt;/a&gt; runs 3 < 5 teams"></head>')
    assert parser.description == "Ana runs 3 < 5 teams"
