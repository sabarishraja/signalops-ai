"""The client report: one campaign as a printable page in which every finding quotes its source."""

from datetime import date
from html import escape
from urllib.parse import urlsplit

from .models import Account, Campaign, Draft, Evidence

CHANNELS = {"email": "Email", "linkedin": "LinkedIn", "cold_call": "Cold call", "follow_up": "Follow-up",
            "objections": "Objection handling", "handoff": "AE handoff"}
MARKS = {"evidence": "mark-src", "seller": "mark-sel", "unsupported": "mark-no"}


def day(value: str | None) -> str:
    try:
        when = date.fromisoformat((value or "")[:10])
    except ValueError:
        return "date unknown"
    return f"{when:%B} {when.day}, {when.year}"


def source(item: Evidence) -> str:
    """A quoted source. Simulated sources, and anything but a web address, are shown without a link."""
    title = escape(item.title)
    if not item.simulated and urlsplit(item.url).scheme in ("http", "https"):
        title = f'<a href="{escape(item.url)}" rel="noopener noreferrer">{title}</a>'
    label = " · Simulated source" if item.simulated else ""
    return (f"<li><q>{escape(item.excerpt)}</q><cite>{title} · published {day(item.published_at)}"
            f" · retrieved {day(item.retrieved_at)}{label}</cite></li>")


def bullets(items: list[str]) -> str:
    return "<ul>" + "".join(f"<li>{escape(item)}</li>" for item in items) + "</ul>" if items else ""


def approved_draft(draft: Draft) -> str:
    lines = "".join(
        f'<p><mark class="{MARKS[line.kind]}">{escape(line.text)}</mark></p>' if line.kind in MARKS
        else f"<p>{escape(line.text)}</p>" for line in draft.review.lines
    ) or f'<p class="plain">{escape(draft.body)}</p>'
    return (f'<article class="approved-draft"><h4>{CHANNELS[draft.channel]}</h4>'
            f'<div class="draft-text">{lines}</div></article>')


def account_section(account: Account) -> str:
    sources = {item.id: item for item in account.evidence}
    facts = [account.domain, account.industry, account.geography, account.size]
    signals = "".join(
        f"<article class=\"signal\"><h4>{escape(signal.category)}</h4><ul class=\"sources\">"
        + "".join(source(sources[item]) for item in signal.evidence_ids if item in sources) + f"</ul><p class=\"note\">What it may mean: {escape(signal.implication)}</p></article>"
        for signal in account.signals
    ) or "<p>No signal could be tied to a source, so none is claimed.</p>"
    fit = "".join(
        f"<p><strong>{escape(item.product)}.</strong> {escape(item.problem)} {escape(item.value)}</p>"
        + bullets(item.questions) for item in account.recommendations[:1]
    ) or "<p>No product fit is suggested from the available sources.</p>"
    roles = ", ".join(escape(item.role) for item in account.personas) or "Unknown"
    action = f"<p><strong>{escape(account.action.next_step.rstrip('.'))}.</strong> {escape(account.action.reason)}</p>" if account.action else ""
    gaps = "<h4>What we could not confirm</h4>" + bullets(account.action.gaps) if account.action and account.action.gaps else ""
    approved = "".join(approved_draft(item) for item in account.drafts if item.status == "approved")
    waiting = sum(item.status == "pending" for item in account.drafts)
    note = f'<p class="note">{waiting} draft{"" if waiting == 1 else "s"} still waiting for review.</p>' if waiting else ""
    simulated = " · Simulated account" if account.mode == "demo" else ""
    return (
        f'<section class="account" id="{escape(account.id)}"><header><div><h2>{escape(account.name)}</h2>'
        f"<p>{escape(' · '.join(item for item in facts if item and item != 'Unknown'))}{simulated}</p></div>"
        f'<p class="score"><strong>{account.score}</strong> / 100<span>{account.priority} priority</span></p></header>'
        f"<h3>Why now</h3>{signals}"
        f"<h3>Where the product may fit</h3><p class=\"note\">A hypothesis to test in conversation, not a finding.</p>{fit}"
        f"<h3>Who to talk to</h3><p>{roles}</p><h3>Next step</h3>{action}{gaps}"
        f"<h3>Approved outreach</h3>{approved or '<p>None yet.</p>'}{note}</section>"
    )


def render(campaign: Campaign, accounts: list[Account], prepared_for: str, seller: str, created: str) -> str:
    ranked = sorted(accounts, key=lambda item: (-item.score, item.name.casefold()))
    rows = "".join(
        f'<tr><td><a href="#{escape(item.id)}">{escape(item.name)}</a></td><td>{item.score}</td>'
        f"<td>{escape(item.strongest_signal or 'None found')}</td><td>{len(item.evidence)}</td>"
        f"<td>{sum(draft.status == 'approved' for draft in item.drafts)}</td></tr>" for item in ranked
    )
    table = (
        '<div class="table"><table><thead><tr><th scope="col">Account</th><th scope="col">Fit score</th>'
        '<th scope="col">Strongest signal</th><th scope="col">Sources</th><th scope="col">Approved drafts</th></tr></thead>'
        f"<tbody>{rows}</tbody></table></div>" if ranked else "<p>This campaign has no accounts yet. Run it, then reopen this report.</p>"
    )
    demo = ('<p class="demo">Simulated data: these companies and sources are fictional.</p>'
            if campaign.mode == "demo" else "")
    unsourced = any(line.kind == "unsupported" for item in ranked for draft in item.drafts
                    if draft.status == "approved" for line in draft.review.lines)
    missing = ' <mark class="mark-no">No source found</mark>' if unsourced else ""
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1"><meta name="robots" content="noindex">'
        f"<title>{escape(campaign.name)} | Account research</title>"
        '<link rel="stylesheet" href="/static/tokens.css"><link rel="stylesheet" href="/static/report.css">'
        '<script type="module" src="/static/report.js"></script></head><body><main>'
        '<button type="button" id="print">Print or save as PDF</button>'
        f'<header class="cover"><p>{escape(prepared_for)}</p><h1>{escape(campaign.name)}</h1>'
        f"<p>{escape(campaign.objective)}</p><p>Seller: {escape(seller)} · Prepared {day(created)}</p>{demo}</header>{table}"
        '<p class="key"><mark class="mark-src">From a source</mark> <mark class="mark-sel">Seller claim</mark>'
        f"{missing} Unmarked lines are questions or framing. The fit score orders research and does not predict a purchase.</p>"
        + "".join(account_section(item) for item in ranked)
        + "<footer>Prepared with SignalOps AI, an independent project. Not affiliated with any vendor named here.</footer>"
        "</main></body></html>"
    )
