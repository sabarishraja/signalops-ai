import json
from pathlib import Path

from signalops import agents, evals
from signalops.providers import Classification

ROOT = Path(__file__).resolve().parents[1] / "evals"


def test_cases_are_well_formed():
    signals = evals.load_signal_cases()
    assert len(signals) >= 40
    assert len({case["id"] for case in signals}) == len(signals)
    covered = set()
    for case in signals:
        assert set(case["expected"]) <= set(agents.RULES), case["id"]
        covered |= set(case["expected"])
    assert covered == set(agents.RULES)
    holdout = evals.load_signal_cases(ROOT / "holdout.json")
    assert len(holdout) >= 20
    assert not {case["id"] for case in holdout} & {case["id"] for case in signals}
    assert all(set(case["expected"]) <= set(agents.RULES) for case in holdout)
    lines = evals.load_line_cases()
    assert sum(len(case["lines"]) for case in lines["cases"]) >= 25
    assert {line["kind"] for case in lines["cases"] for line in case["lines"]} == {"evidence", "seller", "ask", "unsupported"}


def test_offline_scores_meet_baseline():
    baseline = json.loads((ROOT / "baseline.json").read_text(encoding="utf-8"))
    signals = evals.evaluate_signals(evals.load_signal_cases())
    lines = evals.evaluate_lines(evals.load_line_cases())
    assert signals.overall.precision >= baseline["signals"]["precision"], evals.render(signals, lines)
    assert signals.overall.recall >= baseline["signals"]["recall"], evals.render(signals, lines)
    assert lines.accuracy >= baseline["lines"]["accuracy"], evals.render(signals, lines)
    assert lines.unsupported_caught >= baseline["lines"]["unsupported_caught"], evals.render(signals, lines)
    holdout = evals.evaluate_signals(evals.load_signal_cases(ROOT / "holdout.json"))
    assert holdout.overall.precision >= baseline["holdout"]["precision"], evals.render(signals, lines, holdout)
    assert holdout.overall.recall >= baseline["holdout"]["recall"], evals.render(signals, lines, holdout)


def test_report_names_every_miss():
    signals = evals.evaluate_signals(evals.load_signal_cases())
    lines = evals.evaluate_lines(evals.load_line_cases())
    report = evals.render(signals, lines)
    assert "## Signal detection" in report and "## Line attribution" in report
    for case_id, _ in signals.misses + signals.false_alarms:
        assert case_id in report
    for case_id, _, _, _ in lines.misses:
        assert case_id in report


class OneVote:
    """A stand-in classifier that votes for one category with a verbatim quote."""

    def classify(self, evidence, categories):
        item = evidence[0]
        if "billing system" in item.excerpt:
            return [Classification(evidence_id=item.id, category="modernization", quote=item.excerpt[:60])]
        return []


def test_model_vote_is_counted():
    cases = [case for case in evals.load_signal_cases() if case["id"] == "modernization-3"]
    assert evals.evaluate_signals(cases, OneVote()).overall.recall == 1.0
