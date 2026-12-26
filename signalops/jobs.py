"""Open roles from a company's public job board, through the vendor's documented public API.

A board is used only when the company's own pages link to it. One careers page and one API call at most for each account.
"""

import re
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from typing import Any
from urllib.parse import parse_qs, quote, unquote, urljoin, urlsplit

from . import providers
from .models import Account, Evidence, Scout, now
from .store import identifier

MAX_ROLES = 2
LEVER_LIMIT = 100
TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")
ASHBY_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ._-]{0,99}")  # Ashby puts the company's name in the address, spaces included.
CAREERS_PATH = re.compile(
    r"^/(?:[a-z]{2}(?:[-_][a-z]{2})?/)?(?:(?:company|about|about-us)/)?"
    r"(?:careers?|jobs|join-us|work-with-us|open-positions|open-roles)(?:[/.]|$)", re.I)
CAREERS_HOST = re.compile(r"^(?:careers?|jobs)\.", re.I)

ENGINEERING = re.compile(r"\b(?:engineers?|engineering|developers?|architects?|scientists?|SRE|devops|programmers?)\b", re.I)
# "Sales Engineer, AI" sells AI. It is not a sign that the company is building it.
SELLING = re.compile(
    r"\b(?:sales|pre-?sales|account|business develop\w*|partner|marketing|recruit\w*|talent|sourcer|advocate|relations|evangelist|"
    r"solutions? (?:engineer|architect|developer)\w*|customer (?:engineer|success|support)\w*)\b", re.I)
HIRING_RULES = ("ai_hiring", "platform_hiring")


@dataclass(frozen=True)
class Board:
    vendor: str
    token: str
    page: str
    api: str
    hosts: tuple[str, ...]  # Where this vendor publishes a single job.


@dataclass(frozen=True)
class Role:
    title: str
    url: str
    team: str = ""
    location: str = ""
    published_at: str | None = None


def board_of(url: str) -> Board | None:
    """The job board an address belongs to, or None. The token is checked before it goes into another address."""
    try:
        parts = urlsplit(url.strip())
        host = (parts.hostname or "").lower()
    except ValueError:
        return None
    if parts.scheme not in ("http", "https"):
        return None
    token = unquote(parts.path.strip("/").split("/")[0])
    if host in ("boards.greenhouse.io", "job-boards.greenhouse.io"):
        if token == "embed":
            token = parse_qs(parts.query).get("for", [""])[0]
        if not TOKEN.fullmatch(token):
            return None
        name = quote(token, safe="")
        return Board("Greenhouse", token, f"https://{host}/{name}", f"https://boards-api.greenhouse.io/v1/boards/{name}/jobs",
                     ("boards.greenhouse.io", "job-boards.greenhouse.io"))
    if host in ("jobs.lever.co", "jobs.eu.lever.co"):
        if not TOKEN.fullmatch(token):
            return None
        name = quote(token, safe="")
        api = "api.eu.lever.co" if host == "jobs.eu.lever.co" else "api.lever.co"
        return Board("Lever", token, f"https://{host}/{name}", f"https://{api}/v0/postings/{name}?mode=json&limit={LEVER_LIMIT}", (host,))
    if host == "jobs.ashbyhq.com":
        if not ASHBY_NAME.fullmatch(token):
            return None
        name = quote(token, safe="")
        return Board("Ashby", token, f"https://{host}/{name}", f"https://api.ashbyhq.com/posting-api/job-board/{name}", (host,))
    return None


def is_careers(page_url: str, url: str) -> bool:
    try:
        parts, host = urlsplit(url), urlsplit(page_url).hostname or ""
        return (parts.scheme in ("http", "https") and providers.same_site(host, parts.hostname or "")
                and bool(CAREERS_PATH.search(parts.path) or CAREERS_HOST.search(parts.hostname or "")))
    except ValueError:
        return False


def job_links(page_url: str, links: Collection[str]) -> list[str]:
    """Job boards a page links to, then its best same-site careers link."""
    boards: dict[Board, str] = {}
    careers = []
    for href in links:
        try:
            url = urljoin(page_url, href).split("#", 1)[0]
        except ValueError:
            continue
        board = board_of(url)
        if board:
            boards.setdefault(board, url)
        elif is_careers(page_url, url) and url.rstrip("/") != page_url.rstrip("/"):
            careers.append(url)
    return [*list(boards.values())[:5], *sorted(dict.fromkeys(careers), key=lambda url: len(urlsplit(url).path))[:1]]


def pick_board(domain: str, links: Collection[str]) -> Board | None:
    """The first board linked, unless another one is named like the company: a blog post may link to a customer's jobs."""
    label = re.sub(r"[^a-z0-9]", "", domain.split(".")[0])

    def alike(board: Board) -> bool:
        token = re.sub(r"[^a-z0-9]", "", board.token.lower())
        return bool(token) and (token in label or label in token)

    boards = [board for board in map(board_of, links) if board]
    return next(filter(alike, boards), boards[0] if boards else None)


def _text(value: Any, limit: int) -> str:
    """One plain line from a vendor's field, without markup or control characters."""
    if not isinstance(value, str):
        return ""
    value = re.sub(r"<[^<>]{0,200}>", " ", value[:1000])
    return providers.clean("".join(char if char.isprintable() else " " for char in value), limit).strip(" .!?")


def _field(row: dict[str, Any], *path: str) -> Any:
    value: Any = row
    for key in path:
        value = value.get(key) if isinstance(value, dict) else None
    return value


def _job_url(value: Any, board: Board, domain: str) -> str | None:
    if not isinstance(value, str):
        return None
    try:
        scheme, host, _, _ = providers.parse_public_url(value)
    except providers.ProviderError:
        return None
    return value if scheme == "https" and (host in board.hosts or providers.same_site(host, domain)) else None


def read_board(board: Board, domain: str) -> tuple[int, list[Role]]:
    """How many open roles the board lists, and those with an address that can be shown."""
    data = providers.fetch_json(board.api)
    rows = data if board.vendor == "Lever" else data.get("jobs") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        raise providers.ProviderError(f"The {board.vendor} job board answered in an unknown format.")
    count = 0
    roles: dict[str, Role] = {}
    for row in rows:
        if not isinstance(row, dict) or row.get("isListed") is False:
            continue
        title = _text(row.get("text" if board.vendor == "Lever" else "title"), 140)
        if not title:
            continue
        count += 1
        published = None
        if board.vendor == "Greenhouse":  # updated_at is not a publication date, so no date is kept.
            link, team, location = row.get("absolute_url"), None, _field(row, "location", "name")
        elif board.vendor == "Lever":
            link, location = row.get("hostedUrl"), _field(row, "categories", "location")
            team = _field(row, "categories", "team") or _field(row, "categories", "department")
        else:
            link, team, location = row.get("jobUrl"), row.get("team") or row.get("department"), row.get("location")
            stated = row.get("publishedAt")
            published = providers._iso_date(stated) if isinstance(stated, str) else None
        url = _job_url(link, board, domain)
        if url:
            roles.setdefault(url, Role(title, url, _text(team, 80), _text(location, 80), published))
    return count, list(roles.values())


def _hiring_rules(text: str) -> set[str]:
    """The built-in hiring signals a text would raise."""
    from .agents import RULES, objection  # agents imports providers, which reaches this module.

    return {key for key in HIRING_RULES for sentence in re.split(r"[.!?\n]+", text)
            if re.search(RULES[key].pattern, sentence, re.I) and not objection(sentence, RULES[key].kind == "timing")}


def _excerpt(role: Role, engineering: bool) -> str:
    title = re.sub(r"\b(Sr|Jr)\.", r"\1", role.title)  # A full stop would end the sentence before the role is named.
    # The hiring rules look for "open role". A sales job that an agent asked about must not read as engineering hiring.
    lines = [f"{'Open role' if engineering else 'Job listed'}: {title}."]
    lines += [f"Team: {role.team}."] if role.team else []
    lines += [f"Location: {role.location}."] if role.location else []
    return " ".join(lines)


def choose(roles: Sequence[Role], scouts: Sequence[Scout]) -> list[tuple[Role, str]]:
    """At most two roles with their excerpts: what an agent asked about, then engineering roles the hiring rules know.
    A role that adds a new reason goes first. Ties go by address, so an unchanged board gives the same roles."""
    from .scouts import pattern_of  # Here, because scouts imports providers, which imports this module.

    phrases = {
        scout.id: re.compile(pattern_of(scout.phrases), re.I)
        for scout in scouts if "jobs" in scout.sources
    }
    pool: list[tuple[bool, set[str], Role, str]] = []
    for role in roles:
        engineering = bool(ENGINEERING.search(role.title)) and not SELLING.search(role.title)
        excerpt = _excerpt(role, engineering)
        rules = _hiring_rules(excerpt)
        if rules and not engineering:
            continue
        asked = {key for key, pattern in phrases.items() if pattern.search(role.title)}
        if asked or rules:
            pool.append((bool(asked), asked or rules, role, excerpt))
    chosen: list[tuple[Role, str]] = []
    covered: set[str] = set()
    while pool and len(chosen) < MAX_ROLES:
        best = min(pool, key=lambda item: (not item[0], not item[1] - covered, item[2].url))
        pool.remove(best)
        covered |= best[1]
        chosen.append((best[2], best[3]))
    return chosen


def research(account: Account, links: Collection[str], visited: Collection[str], scouts: Sequence[Scout]) -> list[Evidence]:
    """Find the board behind these links, read it, and note each place tried. Never raises ProviderError."""
    board = pick_board(account.domain, links)
    careers = next((url for url in links if not board_of(url) and is_careers(f"https://{account.domain}/", url)), None)
    if board is None and careers and careers not in visited:
        try:
            try:
                page, found = providers.fetch_page_and_links(careers, account.id)
                address = page.url
            except providers.EmptySource as exc:  # Many careers pages are only a script that loads the board.
                found, address = exc.links, exc.url
            board = pick_board(account.domain, found)
            if board:
                providers.note_visit(account, "jobs", address, "read", f"Careers page. It links to a {board.vendor} job board.")
            else:
                providers.note_visit(account, "jobs", address, "nothing", "The careers page links to no job board that can be read.")
        except providers.ProviderError as exc:
            providers.note_visit(account, "jobs", careers, providers.outcome_of(exc), str(exc))
    if board is None:
        return []
    try:
        count, roles = read_board(board, account.domain)
    except providers.ProviderError as exc:
        providers.note_visit(account, "jobs", board.page, providers.outcome_of(exc), str(exc))
        return []
    chosen = choose(roles, scouts)
    first = "the first " if board.vendor == "Lever" and count >= LEVER_LIMIT else ""
    read = f"Read {first}{count} open role{'' if count == 1 else 's'}."
    if not count:
        read, result = "The job board lists no open roles.", ""
    else:
        result = f" Kept {len(chosen)}." if chosen else " None matched."
    providers.note_visit(account, "jobs", board.page, "read" if chosen else "nothing", read + result)
    return [
        Evidence(
            id=identifier(account.id, role.url), title=f"Careers · {role.title}", url=role.url, excerpt=excerpt,
            retrieved_at=now(), source_type="Job posting", published_at=role.published_at,
            origin=f"Public job board ({board.vendor})",
        )
        for role, excerpt in chosen
    ]
