"""The front page's "write your own line": the real rule-based Fact-checker against the two sources shown there."""

from pydantic import Field

from . import agents
from .models import Account, Evidence, LineKind, Recommendation, Record

PAGE = "Aster Relay announced the launch of AI agents for triaging support conversations and drafting responses for operator review."
CLAIM = "New AI workloads may create model-access, routing, or usage-visibility gaps."
STAMP = "2026-11-28T00:00:00+00:00"


class LineInput(Record):
    line: str = Field(min_length=1, max_length=160)


class Tried(Record):
    kind: LineKind
    source: str | None = None  # "page" or "profile": which of the two backs it.


def _account() -> Account:
    account = Account(
        id="try", campaign_id="try", name="Aster Relay", domain="aster-relay.example", mode="demo", industry="Software", description="", created_at=STAMP,
        updated_at=STAMP, geography="Unknown", size="Unknown", discovery_reason="Front page example", origin="Front page example", urls=[],
    )
    account.evidence = [Evidence(id="page", title="Product note", url="https://aster-relay.example/note", excerpt=PAGE, retrieved_at=STAMP,
                                 source_type="Public webpage", published_at="2026-11-28", origin="Front page example")]
    account.signals = agents.detect_signals(account)
    account.recommendations = [Recommendation(product="Your product", product_id="yours", url="https://yours.example/", signal_ids=[item.id for item in account.signals], problem=CLAIM, value=CLAIM,
                                              confidence="Medium", questions=[], disqualifiers=[])]
    return account


ACCOUNT = _account()


def check(line: str) -> Tried:
    """A line of several sentences is only as good as its weakest."""
    kinds = [item.kind for item in agents.attribute_lines(line, ACCOUNT)]
    kind = next((item for item in ("unsupported", "seller", "evidence") if item in kinds), "ask")
    return Tried(kind=kind, source={"evidence": "page", "seller": "profile"}.get(kind))  # type: ignore[arg-type]
