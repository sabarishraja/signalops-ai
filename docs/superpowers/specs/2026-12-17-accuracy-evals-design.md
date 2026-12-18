# Phase 2: accuracy evals

Status: decided by the supervisor on the author's instruction to proceed without approval · 2026-12-17

## Why

The product claims that signals are grounded and that every line traces to a source. A GTM Engineer reviewer will ask how accurate that is. Phase 2 answers with numbers measured against a labeled set, in a report that anyone can rerun. A CI gate keeps a change from quietly making accuracy worse.

## Goals

1. **Labeled cases in `evals/`, all about fictional companies:**
   - `signals.json`: public-announcement-style excerpts, each labeled with the signal categories it explicitly states. The set includes hard negatives: hedged plans ("exploring", "might"), cancelled or paused projects, vendor news that is not about the company itself, and prompt-injection text.
   - `lines.json`: small accounts with evidence, plus outreach lines labeled with their expected attribution kind.
2. **Harness:** `python -m signalops.evals` prints a Markdown report and can write it to a file with `--out`.
   - Signal detection: per-category and overall precision, recall and F1, plus every miss and false alarm with its case id.
   - Line attribution: accuracy, a confusion matrix, and the misses.
   - `--model` also runs the configured OpenAI-compatible classifier as the second vote, as live campaigns do, so rules-only and rules-plus-model can be compared.
3. **Regression gate:** `evals/baseline.json` holds the minimum scores. `tests/test_evals.py` runs the offline (rules) eval and fails when a score drops below the baseline. The baseline is the current measured score, rounded down. The test also checks that every case is well formed and that every expected category exists.
4. **Results in the README:** a short "Accuracy" section with the current offline numbers and how to rerun them.

## Non-goals

- Live web fetching inside evals. Cases are fixed text, so results are repeatable.
- Making the rules look good. The labels say what a careful human reader would mark, even where the rules miss.
- Scoring discovery quality or draft persuasiveness.

## Anti-goals

- Real company names or claims presented as fact in the cases.
- An eval that needs network access or keys to pass CI.
- Tuning labels to the rules' output.

## Approaches considered

- **Fixed labeled set plus a Python harness and a CI threshold (chosen).** Repeatable, free and reviewable in a pull request.
- **LLM-as-judge on live runs.** Rejected for the gate: it isn't repeatable and costs money. It might be worth adding later as a separate report.
- **An external eval tool (promptfoo, DeepEval).** Rejected: a new toolchain for two small, deterministic measurements.

## Left to the builder

- The exact case count: at least 40 signal cases covering every category, and at least 25 labeled lines.
- The report layout.
