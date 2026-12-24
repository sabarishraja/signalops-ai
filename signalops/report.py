"""The client report: one campaign as a printable page in which every finding quotes its source."""

from datetime import date
from html import escape
from urllib.parse import urlsplit

from .models import Account, Campaign, Draft, Evidence, LineCheck

CHANNELS = {"email": "Email", "linkedin": "LinkedIn", "cold_call": "Cold call", "follow_up": "Follow-up",
            "objections": "Objection handling", "handoff": "AE handoff"}
MARKS = {"evidence": ("src", "Source"), "seller": ("sel", "Seller claim"), "unsupported": ("no", "No source")}
NUMBERS = ("no", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten")


def number(value: int) -> str:
    return NUMBERS[value] if value < len(NUMBERS) else str(value)


def day(value: str | None) -> str:
    try:
        when = date.fromisoformat((value or "")[:10])
    except ValueError:
        return "date unknown"
    return f"{when:%b} {when.day}, {when.year}"


def source(item: Evidence) -> str:
    """A quoted source. Simulated sources, and anything but a web address, are shown without a link."""
    title = escape(item.title)
    if not item.simulated and urlsplit(item.url).scheme in ("http", "https"):
        title = f'<a href="{escape(item.url)}" rel="noopener noreferrer">{title}</a>'
    label = " · Simulated source" if item.simulated else f" · Retrieved {day(item.retrieved_at)}"
    return (f'<li><p>“{escape(item.excerpt)}”</p><cite><strong>{title}</strong> · {day(item.published_at)}{label}</cite></li>')


def bullets(items: list[str]) -> str:
    return "<ul>" + "".join(f"<li>{escape(item)}</li>" for item in items) + "</ul>" if items else ""


def draft_line(line: LineCheck, confirmed: list[str]) -> str:
    """One line beside its label. The label is always a word, so a black and white print still says it."""
    if line.kind in MARKS:
        kind, label = MARKS[line.kind]
        note = "<small>Confirmed by the person who approved it</small>" if line.kind == "unsupported" and line.text in confirmed else ""
        return f'<li><span><span class="chip chip-{kind}">{label}</span></span><p><mark class="mark-{kind}">{escape(line.text)}</mark>{note}</p></li>'
    label = "Question" if line.text.strip().endswith("?") else "Framing"
    return f'<li><span><span class="chip chip-plain">{label}</span></span><p>{escape(line.text)}</p></li>'


def approved_draft(draft: Draft) -> str:
    name = CHANNELS[draft.channel]
    title = name if draft.channel in ("linkedin", "handoff") else name.lower()
    lines = "".join(draft_line(line, draft.confirmed_lines) for line in draft.review.lines)
    body = f'<ul class="lines">{lines}</ul>' if lines else f'<p class="plain">{escape(draft.body)}</p>'
    return f'<article class="approved-draft"><h3>Approved {title}</h3>{body}</article>'


def account_section(account: Account) -> str:
    sources = {item.id: item for item in account.evidence}
    size = f"{account.size} people" if account.size[-1:].isdigit() else account.size
    facts = [account.industry, account.geography, size, account.domain]
    signals = "".join(
        f'<article class="signal"><h4>{escape(signal.category)}</h4><ul class="sources">'
        + "".join(source(sources[item]) for item in signal.evidence_ids if item in sources)
        + f"</ul><p><strong>What it may mean:</strong> {escape(signal.implication)}</p></article>"
        for signal in account.signals
    ) or "<p>No signal could be tied to a source, so none is claimed.</p>"
    fit = "".join(
        f'<h3>Where the product may fit</h3><p><span class="chip chip-sel">Seller claim</span> A hypothesis to test in conversation, not a finding.</p>'
        f"<p><strong>{escape(item.product)}.</strong> {escape(item.problem)} {escape(item.value)}</p>{bullets(item.questions)}"
        for item in account.recommendations[:1]
    )
    people = "".join(f"<p><strong>{escape(item.role)}.</strong> {escape(item.responsibilities)}</p>" for item in account.personas)
    roles = f"<h3>Who to talk to</h3>{people}" if people else ""
    gaps = "<h3>Still to confirm</h3>" + bullets(account.action.gaps) if account.action and account.action.gaps else ""
    approved = "".join(approved_draft(item) for item in account.drafts if item.status == "approved")
    waiting = sum(item.status == "pending" for item in account.drafts)
    note = f'<p class="note">{waiting} draft{" is" if waiting == 1 else "s are"} still waiting for review.</p>' if waiting else ""
    simulated = " · Simulated account" if account.mode == "demo" else ""
    return (
        f'<section class="account" id="{escape(account.id)}"><header><h2>{escape(account.name)}</h2>'
        f"<p class=\"score\">Fit {account.score} of 100</p></header>"
        f"<p class=\"facts\">{escape(' · '.join(item for item in facts if item and item != 'Unknown'))}{simulated}</p>"
        f"<h3>Why now</h3>{signals}{fit}{roles}{approved}{note}{gaps}</section>"
    )


def summary(accounts: list[Account]) -> str:
    """The campaign in one sentence."""
    dated = sum(bool(item.signals) for item in accounts)
    approved = sum(draft.status == "approved" for item in accounts for draft in item.drafts)
    total = len(accounts)
    return (f"{number(total).capitalize()} compan{'y' if total == 1 else 'ies'} researched, {number(dated)} with a reason to talk now, "
            f"{number(approved)} message{'' if approved == 1 else 's'} approved.")


def render(campaign: Campaign, accounts: list[Account], prepared_for: str, seller: str, created: str) -> str:
    ranked = sorted(accounts, key=lambda item: (-item.score, item.name.casefold()))
    rows = "".join(
        f'<tr><th scope="row"><a href="#{escape(item.id)}">{escape(item.name)}</a></th><td>{item.score}</td>'
        f"<td>{escape(item.strongest_signal or 'None found')}</td><td>{len(item.evidence)}</td>"
        f"<td>{sum(draft.status == 'approved' for draft in item.drafts)}</td></tr>" for item in ranked
    )
    table = (
        '<div class="table"><table><thead><tr><th scope="col">Account</th><th scope="col">Fit</th>'
        '<th scope="col">Strongest signal</th><th scope="col">Sources</th><th scope="col">Approved</th></tr></thead>'
        f'<tbody>{rows}</tbody></table></div><p class="note">Fit orders the research. It does not predict a purchase.</p>' if ranked
        else "<p>This campaign has no accounts yet. Run it, then reopen this report.</p>"
    )
    demo = ('<p class="demo">Simulated data: these companies and sources are fictional.</p>'
            if campaign.mode == "demo" else "")
    client = f"For {escape(prepared_for)}. " if prepared_for else ""
    # The agency name and logo are typed on this page and stay in that browser: report.js keeps them.
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1"><meta name="robots" content="noindex">'
        f"<title>{escape(campaign.name)} | Account research</title>"
        '<link rel="stylesheet" href="/static/tokens.css"><link rel="stylesheet" href="/static/report.css">'
        '<script type="module" src="/static/report.js"></script></head><body>'
        '<div class="tools"><p id="brand-status" role="status">Your name and logo stay in this browser.</p>'
        '<button type="button" id="clear-logo" hidden>Remove logo</button><button type="button" id="print">Print or save as PDF</button></div><main>'
        '<header class="cover"><div class="brand"><label class="logo" id="logo"><span>Your logo</span>'
        '<input type="file" id="logo-file" accept="image/png,image/jpeg,image/webp" aria-label="Your logo"></label>'
        '<input type="text" id="agency" maxlength="80" placeholder="Your agency name" aria-label="Your agency name" autocomplete="organization">'
        f'<p>Prepared {day(created)}</p></div><h1>{escape(campaign.name)}</h1>'
        f'<p class="summary">{client}{summary(ranked)}</p><p class="note">{escape(campaign.objective)} Researched for {escape(seller)}.</p>{demo}</header>{table}'
        + "".join(account_section(item) for item in ranked)
        + '<footer>Prepared <span id="prepared-by"></span>with SignalOps. Not affiliated with any vendor named here.</footer>'
        "</main></body></html>"
    )
