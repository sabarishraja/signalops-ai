"""Who the agents are, and how they have done in one workspace. Every number is counted from stored steps, drafts and marks."""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from statistics import median

from . import agents, workflow
from .models import AgentStats, AgentView, Draft, Scout, SignalRuleView, Step, Verdict

SIGNALS_KEY = "signals"  # The built-in agent that people's marks belong to when no scout found the signal.
WRITER_KEY = "writer"
RECENT = 20


@dataclass(frozen=True)
class BuiltIn:
    key: str
    stage: str
    name: str
    job: str
    reads: str
    grounds: str
    limits: str
    uses_model: bool = False


BUILT_IN = (
    BuiltIn("discovery", workflow.DISCOVERY, "Account Discovery", "Finds companies that fit the campaign.",
            "Your list, or news search, or Hunter Discover.",
            "A company must be named in a search result, match the filters you set, or be on your list.",
            "Up to 12 accounts for each campaign. Leaves out publishers and your competitors.", True),
    BuiltIn("research", workflow.RESEARCH, "Company Research", "Reads what each company says in public and stores it.",
            "Company pages, their newsroom, news search and public job boards.",
            "Stores the page’s own words with its address and the date it was read.",
            "A few pages for each account. Follows robots rules. Never reads LinkedIn or pages behind a login."),
    BuiltIn(SIGNALS_KEY, workflow.SIGNALS, "Buying Signal", "Decides whether a stored page gives a reason to write.",
            "Only the stored sources.",
            "A sentence must state that the company has started or done something. Fifteen rules look for this, and a model may "
            "add a sentence if it quotes it word for word.",
            "Turns down plans, forecasts, paused work and copy that speaks to the reader.", True),
    BuiltIn("products", workflow.PRODUCT, "Product Matching", "Connects signals to what you sell.",
            "The signals found and your profile.", "A product lists the signals it fits. More of them, and stronger ones, rank higher.",
            "Up to three products for each account. No signal, no product."),
    BuiltIn("personas", workflow.PERSONA, "Persona Intelligence", "Suggests which roles to talk to.",
            "The buyer roles in your profile.", "The roles of the best matching product.", "Suggests roles. Finding a person is up to you."),
    BuiltIn(WRITER_KEY, workflow.OUTREACH, "Writer", "Drafts six messages and revises them once if the Fact-checker objects.",
            "Stored sources, the matched product and the role.", "Every statement about the company has to come from a stored source.",
            "Two rounds. With the Fact-checker, up to four model calls for each account, counted here.", True),
    BuiltIn("checker", workflow.QUALITY, "Fact-checker", "Ties every line to a source, or says that nothing backs it.",
            "The drafts and the stored sources.",
            "A line counts as sourced when it names a found signal or shares enough of a source’s words. A model can only take support away.",
            "Checks again by rules after every edit. A draft with an unsourced line needs your confirmation."),
    BuiltIn("priority", workflow.STRATEGY, "Prioritization", "Scores each account and says what to do next.",
            "Everything above.", "Up to 100 points: fit 25, signals 25, product 20, recency 15, sources 10, role 5.",
            "The score orders your queue. It is not a chance of buying."),
)


def _number(value: int | str | None) -> int:
    return value if isinstance(value, int) else 0


def _stats(steps: Sequence[Step], finds: bool = False) -> AgentStats:
    ended = [item for item in steps if item.status != "running"]
    times = [item.duration_ms for item in ended if item.duration_ms is not None and item.status != "failed"]
    return AgentStats(
        turns=len(ended), failed=sum(item.status == "failed" for item in ended),
        fell_back=sum(bool(_number(item.outputs.get("fell_back"))) for item in ended),
        found=sum(bool(_number(item.outputs.get("found", item.outputs.get("signals")))) for item in ended) if finds else None,
        median_ms=round(median(times)) if times else None,
        model_calls=sum(_number(item.outputs.get("model_calls")) for item in ended),
        tokens=sum(_number(item.outputs.get("tokens")) for item in ended),
        searches=sum(_number(item.outputs.get("searches")) for item in ended),
        last_at=max((item.finished_at or item.started_at for item in ended), default=None),
    )


def _marks(verdicts: Iterable[Verdict], agent_id: str) -> tuple[int, int]:
    mine = [item.verdict for item in verdicts if item.agent_id == agent_id]
    return mine.count("right"), mine.count("wrong")


def views(scouts: Sequence[Scout], steps: Sequence[Step], verdicts: Sequence[Verdict], drafts: Sequence[Draft],
          campaigns: dict[str, list[str]]) -> list[AgentView]:
    """The built-in agents in the order they work, then the company's own. `campaigns`: scout id to campaign names."""
    result = []
    for item in BUILT_IN:
        stats = _stats([step for step in steps if step.name == item.stage and not step.agent_id], item.key == SIGNALS_KEY)
        if item.key == SIGNALS_KEY:
            stats.right, stats.wrong = _marks(verdicts, SIGNALS_KEY)
        if item.key == WRITER_KEY:
            approved = [draft for draft in drafts if draft.status == "approved"]
            stats.approved = len(approved)
            stats.unedited = sum(draft.body == draft.generated_body for draft in approved)
        result.append(AgentView(key=item.key, name=item.name, job=item.job, reads=item.reads, grounds=item.grounds,
                                limits=item.limits, uses_model=item.uses_model, stats=stats))
    kinds = {"company": "company pages", "news": "news", "jobs": "job posts"}
    for scout in scouts:
        stats = _stats([step for step in steps if step.agent_id == scout.id], True)
        stats.right, stats.wrong = _marks(verdicts, scout.id)
        result.append(AgentView(
            key=scout.id, name=scout.name, scout=scout, job=scout.looks_for,
            reads="Stored " + ", ".join(kinds[item] for item in scout.sources) + (", and one news search of its own" if scout.search else "") + ".",
            grounds="A sentence with one of your phrases, or one a model quotes word for word. Plans and forecasts are turned down.",
            limits=f"One model call for each account, in live research only. Adds {scout.points} points to the signal score.",
            uses_model=True, campaigns=campaigns.get(scout.id, []), stats=stats))
    return result


def rules() -> list[SignalRuleView]:
    return [SignalRuleView(key=key, label=rule.label, points=rule.points, timing=rule.kind == "timing", implication=rule.implication)
            for key, rule in agents.RULES.items()]
