"""Accuracy evals: signal detection and line attribution against labeled, fictional cases.

Run `python -m signalops.evals` for the offline (rules) report, or add `--model` to include the configured
OpenAI-compatible classifier as the second vote, the way live campaigns use it.
"""

import argparse
import json
import os
import sys
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from . import agents
from .models import Account, Campaign, Evidence
from .providers import Classification, OpenAIClassifier
from .sellers import load_sellers

CASES = Path(__file__).resolve().parents[1] / "evals"
LABEL_TO_KEY = {rule.label: key for key, rule in agents.RULES.items()}
KINDS = ("evidence", "seller", "ask", "unsupported")


class Classifier(Protocol):
    def classify(self, evidence: list[Evidence], categories: Mapping[str, str]) -> list[Classification]: ...


@dataclass
class Score:
    tp: int = 0
    fp: int = 0
    fn: int = 0

    @property
    def precision(self) -> float:
        return self.tp / (self.tp + self.fp) if self.tp + self.fp else 1.0

    @property
    def recall(self) -> float:
        return self.tp / (self.tp + self.fn) if self.tp + self.fn else 1.0

    @property
    def f1(self) -> float:
        total = self.precision + self.recall
        return 2 * self.precision * self.recall / total if total else 0.0


@dataclass
class SignalResult:
    cases: int
    overall: Score
    by_category: dict[str, Score]
    misses: list[tuple[str, str]] = field(default_factory=list)
    false_alarms: list[tuple[str, str]] = field(default_factory=list)
    mode: str = "rules"


@dataclass
class LineResult:
    lines: int
    correct: int
    confusion: Counter
    misses: list[tuple[str, str, str, str]] = field(default_factory=list)  # (case, text, expected, got)

    @property
    def accuracy(self) -> float:
        return self.correct / self.lines if self.lines else 1.0

    @property
    def unsupported_caught(self) -> float:
        """Of the lines a reviewer would call unsupported, the share the checker also flags."""
        total = sum(count for (expected, _), count in self.confusion.items() if expected == "unsupported")
        return self.confusion[("unsupported", "unsupported")] / total if total else 1.0


def load_signal_cases(path: Path = CASES / "signals.json") -> list[dict[str, Any]]:
    return json.loads(path.read_text(encoding="utf-8"))["cases"]


def load_line_cases(path: Path = CASES / "lines.json") -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _account(case_id: str, name: str, domain: str, excerpts: list[str]) -> Account:
    stamp = "2026-12-01T00:00:00+00:00"
    account = Account(
        id=f"eval-{case_id}", campaign_id="eval", name=name, domain=domain, mode="live", industry="Unknown", description="",
        created_at=stamp, updated_at=stamp, geography="Unknown", size="Unknown", discovery_reason="Eval case",
        origin="Eval case", urls=[],
    )
    account.evidence = [
        Evidence(
            id=f"{case_id}-{index + 1}", title=f"Source {index + 1}", url=f"https://{domain}/source-{index + 1}",
            excerpt=excerpt, retrieved_at=stamp, source_type="Public webpage", published_at="2026-12-01",
            origin="Eval case",
        )
        for index, excerpt in enumerate(excerpts)
    ]
    return account


def evaluate_signals(cases: list[dict[str, Any]], classifier: Classifier | None = None) -> SignalResult:
    overall = Score()
    by_category = {key: Score() for key in agents.RULES}
    result = SignalResult(cases=len(cases), overall=overall, by_category=by_category, mode="rules and model" if classifier else "rules")
    for case in cases:
        account = _account(case["id"], "Eval Co", "eval.example", [case["excerpt"]])
        votes = classifier.classify(account.evidence, agents.MEANINGS) if classifier else None
        found = {LABEL_TO_KEY[signal.category] for signal in agents.detect_signals(account, votes)}
        expected = set(case["expected"])
        for key in agents.RULES:
            score = by_category[key]
            if key in found and key in expected:
                score.tp += 1
                overall.tp += 1
            elif key in found:
                score.fp += 1
                overall.fp += 1
                result.false_alarms.append((case["id"], key))
            elif key in expected:
                score.fn += 1
                overall.fn += 1
                result.misses.append((case["id"], key))
    return result


def evaluate_lines(data: dict[str, Any]) -> LineResult:
    products = load_sellers()[data.get("seller", "kong")].products
    campaign = Campaign(id="eval", created_at="2026-12-01", name="Eval")
    confusion: Counter = Counter()
    misses: list[tuple[str, str, str, str]] = []
    total = correct = 0
    for case in data["cases"]:
        account = _account(case["id"], case["name"], case["domain"], case["evidence"])
        account.signals = agents.detect_signals(account)
        account.recommendations = agents.match_products(account, campaign, products)
        account.personas = agents.recommend_personas(account, products)
        for line in case["lines"]:
            checks = agents.attribute_lines(line["text"], account)
            # A line split into several sentences is only as supported as its weakest part.
            got = next((item.kind for item in checks if item.kind == "unsupported"), checks[0].kind if checks else "ask")
            confusion[(line["kind"], got)] += 1
            total += 1
            if got == line["kind"]:
                correct += 1
            else:
                misses.append((case["id"], line["text"], line["kind"], got))
    return LineResult(lines=total, correct=correct, confusion=confusion, misses=misses)


def _pct(value: float) -> str:
    return f"{value * 100:.0f}%"


def render(signals: SignalResult, lines: LineResult, holdout: SignalResult | None = None) -> str:
    out = [
        "# SignalOps accuracy report", "",
        f"Mode: {signals.mode}. Cases are fictional and labeled by what a careful reader would mark.", "",
        "## Signal detection", "",
        "Dev set: the cases used while improving the rules.", "",
        f"{signals.cases} excerpts · precision **{_pct(signals.overall.precision)}** · "
        f"recall **{_pct(signals.overall.recall)}** · F1 **{_pct(signals.overall.f1)}**", "",
        "| Category | Precision | Recall | TP | FP | FN |", "| --- | --- | --- | --- | --- | --- |",
    ]
    for key, score in signals.by_category.items():
        out.append(f"| {agents.RULES[key].label} | {_pct(score.precision)} | {_pct(score.recall)} | {score.tp} | {score.fp} | {score.fn} |")
    out += ["", "**Missed:** " + (", ".join(f"`{case}` ({key})" for case, key in signals.misses) or "none")]
    out += ["", "**False alarms:** " + (", ".join(f"`{case}` ({key})" for case, key in signals.false_alarms) or "none")]
    if holdout:
        out += [
            "", "### Holdout", "",
            "Written after the rule changes and never used for tuning, so this is the fairer estimate.", "",
            f"{holdout.cases} excerpts · precision **{_pct(holdout.overall.precision)}** · "
            f"recall **{_pct(holdout.overall.recall)}** · F1 **{_pct(holdout.overall.f1)}**", "",
            "**Missed:** " + (", ".join(f"`{case}` ({key})" for case, key in holdout.misses) or "none"), "",
            "**False alarms:** " + (", ".join(f"`{case}` ({key})" for case, key in holdout.false_alarms) or "none"),
        ]
    out += [
        "", "## Line attribution", "",
        f"{lines.lines} labeled lines · accuracy **{_pct(lines.accuracy)}** · "
        f"unsupported lines caught **{_pct(lines.unsupported_caught)}**", "",
        "| Expected \\ Got | " + " | ".join(KINDS) + " |", "| --- |" + " --- |" * len(KINDS),
    ]
    for expected in KINDS:
        out.append(f"| {expected} | " + " | ".join(str(lines.confusion[(expected, got)]) for got in KINDS) + " |")
    out += ["", "**Misses:**", ""]
    out += [f"- `{case}` expected {expected}, got {got}: {text}" for case, text, expected, got in lines.misses] or ["- none"]
    return "\n".join(out) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Measure signal detection and line attribution accuracy.")
    parser.add_argument("--model", action="store_true", help="Add the configured model as a second vote.")
    parser.add_argument("--out", type=Path, help="Write the Markdown report to this file.")
    args = parser.parse_args(argv)
    classifier = None
    if args.model:
        from dotenv import load_dotenv

        load_dotenv(CASES.parent / ".env")
        key = os.getenv("OPENAI_API_KEY")
        if not key:
            print("Set OPENAI_API_KEY to run the model eval.", file=sys.stderr)
            return 2
        classifier = OpenAIClassifier(
            os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1"), key, os.getenv("OPENAI_MODEL") or "gpt-4o-mini",
        )
    report = render(
        evaluate_signals(load_signal_cases(), classifier), evaluate_lines(load_line_cases()),
        evaluate_signals(load_signal_cases(CASES / "holdout.json"), classifier),
    )
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(report, encoding="utf-8")
    print(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
