"""The places agents look, and which kind of place a stored source came from."""

from .models import Evidence, SourceKind


def kind_of(evidence: Evidence) -> SourceKind:
    """What a company publishes itself, press releases included, is "company". "news" is what others wrote about it."""
    kind = evidence.source_type.strip().casefold()
    if kind in ("job posting", "job board", "careers page"):
        return "jobs"
    if kind in ("news coverage", "news", "news article"):
        return "news"
    return "company"


def catalog(search: bool, model: bool, hunter: bool) -> list[dict[str, str]]:
    """Every place agents look, for the interface. `search`, `model` and `hunter` say which keys this workspace has."""
    def row(key: str, name: str, reads: str, how: str, status: str, note: str) -> dict[str, str]:
        return {"key": key, "name": name, "reads": reads, "how": how, "status": status, "note": note}

    def on(value: bool) -> str:
        return "on" if value else "off"

    names = "The model names the companies in the results." if model else "Without a model, companies are taken from the results' addresses."
    return [
        row("company_pages", "Company pages", "The home page or the address you gave" + (", and pages the search provider finds on the same site" if search else "") + ". Up to three pages for each account.",
            "Fetched directly, after checking the site's robots rules.", "on",
            "A page that cannot be fetched is read through the search provider, unless the site's rules refuse it."
            if search else "A page the site's robots rules refuse is not read."),
        row("newsroom", "Newsroom and blog", "News, press, blog and engineering pages on the company's own site.",
            "By following links from the company's pages.", "on", "They count towards the three pages."),
        row("news_search", "News search (Tavily)", "Excerpts of articles from the last year that name the company, and coverage used to find companies.",
            "Through a search provider. An agent you make can add one search of its own for each account.", on(search),
            f"The articles themselves are not opened. {names}" if search else "Needs a search provider, which whoever runs this server connects."),
        row("job_boards", "Job boards (Greenhouse, Lever, Ashby)", "Open roles: title, team, location, and the date when Ashby states one.",
            "Through each vendor's public API, when the company's own pages link to the board. One careers page is opened to look for it.", "on",
            "Up to two relevant roles are kept for each account. Other job boards are not read."),
        row("hunter_discover", "Hunter Discover", "Companies that match a campaign's filters.", "Through Hunter's API.", on(hunter),
            "It finds companies by filters. A reason to write still has to be found." if hunter else "Needs a Hunter key."),
        row("hunter_contacts", "Hunter Domain Search", "People at a company whose titles match the suggested roles.", "Through Hunter's API.",
            on(hunter), "Only when a person asks for it. No run ever does." if hunter else "Needs a Hunter key."),
        row("linkedin", "LinkedIn", "Nothing.", "Never opened.", "never",
            "LinkedIn's help pages prohibit bots and other unauthorised automated access. Pasted LinkedIn addresses are refused."),
    ]
