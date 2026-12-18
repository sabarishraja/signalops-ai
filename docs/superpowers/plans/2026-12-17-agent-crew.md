# Agent Crew Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a bounded Writer ↔ Fact-checker agent crew that attributes every draft line to a source, a seller claim or a question, and show its trace and line-by-line result in the UI.

**Architecture:** Rule-based line attribution lives in `agents.py`. `signalops/crew.py` holds the writer and checker agents (template/rule and model versions) and the bounded loop. `Workflow` stays the orchestrator: the OUTREACH stage runs the crew, and each stage can store an agent trace on its `Step`.

**Tech Stack:** Python 3.11, Pydantic 2, FastAPI, the existing OpenAI-compatible `_provider_post`, vanilla JS, pytest + Playwright.

**Spec:** `docs/superpowers/specs/2026-12-17-agent-crew-design.md`

## Global Constraints

- At most 4 model calls per account: write, check, revise, re-check. Model agents run only for `live` campaigns when a model is configured. Demo campaigns always use the template writer and rule-based checker.
- A model checker can only downgrade a line to `unsupported`, never upgrade one.
- Unsupported lines are warnings and do not block approval. `verify_draft` critical issues still block it.
- Template drafts for accounts that have a recommendation must come out with zero `unsupported` lines.
- With no model configured, all 74 existing tests still pass without changing what they expect.

## Review Focus

1. **Model returns a draft over the channel's word limit, or with `[E1]` markers.** The checker catches the length, and the writer strips bracketed ids. Test in Task 2: `test_model_writer_strips_citation_markers`.
2. **Model JSON is malformed, or the call fails mid-loop.** Fall back to the template writer or rule checker for that step and note it in the trace. Test in Task 2: `test_model_failure_falls_back_and_is_traced`.
3. **A human edit adds a new sentence.** Re-attribution marks it, with no model call. Test in Task 3: `test_edit_reattributes_lines`.
4. **Old stored drafts and steps have no `lines` or `trace` fields.** They must still load. Pydantic defaults cover this; `test_old_payloads_load` in Task 1.
5. **Evidence ids the model cites that the account doesn't own** are dropped, never kept. Test in Task 2: `test_model_writer_drops_foreign_evidence`.

---

### Task 1: Line attribution

**Files:** Modify `signalops/models.py` and `signalops/agents.py`. Test `tests/test_lines.py`.

**Interfaces (Produces):**
- `LineKind = Literal["evidence", "seller", "ask", "unsupported"]`.
- `LineCheck(Record)`: `text: str`, `kind: LineKind`, `evidence_id: str | None = None`, `note: str = ""`.
- `QualityReview` gains `lines: list[LineCheck] = []` and `rounds: int = 1`.
- `AgentMessage(Record)`: `agent: str`, `action: str`, `detail: str`, `at: str`.
- `Step` gains `trace: list[AgentMessage] = []`.
- `agents.split_lines(body: str) -> list[str]`.
- `agents.attribute_lines(body: str, account: Account) -> list[LineCheck]`. The seller text comes from `account.recommendations` and `account.personas`, so no products argument is needed.
- `agents.coverage(lines) -> tuple[int, int]` returns (traced, claims), where claims means non-`ask` lines.

- [ ] **Step 1: Tests:**
  - `test_template_drafts_are_fully_traced`: for every demo fixture account with a recommendation, run the full pipeline and check that every draft's lines contain no `unsupported`.
  - `test_unsupported_sentence_is_flagged`: "Your CEO told me you are replacing everything next week." is `unsupported`.
  - `test_question_is_ask`.
  - `test_topic_sentence_links_evidence`: the line with the signal topic carries the signal's first evidence id.
  - `test_product_name_is_seller`.
  - `test_old_payloads_load`: `QualityReview` and `Step` validate from dicts without the new fields.
- [ ] **Step 2:** Run them. Expected: FAIL.
- [ ] **Step 3:** Implement. Splitting: break on newlines, then on `(?<=[.?!])\s+`, strip quotes and `Label:` prefixes, and drop empties. A line is `ask` when it ends with `?`, or when all its content words are in `FRAMING` (outreach filler: team, curious, open, connecting, conversation, follow, close, loop, happy, time, priority, engage, working, today, owns, decision, confirm, owner, timing, current, tooling, …) or belong to the account name. It is `evidence` when it contains a valid signal's rule topic (case-insensitive), or shares ≥ 50% of its content words with an owned evidence excerpt. It is `seller` when it contains a recommended product name or persona role, or shares ≥ 50% of its content words with the recommendation's problem/value/question/disqualifier text. Otherwise it is `unsupported`. `verify_draft` sets `review.lines` and adds suggestion `"N line(s) have no traceable source."` when any are unsupported, without changing the status.
- [ ] **Step 4:** Run `pytest -q`. Expected: all pass.
- [ ] **Step 5:** Commit `feat: attribute every draft line to a source, seller claim or question`.

### Task 2: The crew

**Files:** Create `signalops/crew.py` and `tests/test_crew.py`.

**Interfaces (Produces):**
- `Drafted = dict[Channel, tuple[str, list[str]]]`.
- `class Writer(Protocol)`: `name: str`; `write(self, account: Account, feedback: dict[Channel, list[str]]) -> Drafted`.
- `class Checker(Protocol)`: `name: str`; `check(self, drafts: list[Draft], account: Account) -> None`. It sets `draft.review` in place.
- `TemplateWriter` wraps `agents._copy`. `RuleChecker` uses `verify_draft`.
- `ModelWriter(model: OpenAIClassifier)` makes one call per write. `ModelChecker(model)` makes one call per check and can only set lines to `unsupported`, adding a note.
- `run_crew(account: Account, writer: Writer, checker: Checker, fallback_writer: Writer, max_rounds: int = 2) -> tuple[list[Draft], list[AgentMessage]]`.
  - Round 1: write, then check.
  - If any draft has unsupported lines or critical issues, and the writer is not the template writer, write again with per-channel feedback (issues plus unsupported line texts), then check again.
  - Keep the round with more passing drafts and fewer unsupported lines.
  - If any writer or checker call raises `ProviderError` or `ValidationError`, use the fallback (TemplateWriter or RuleChecker) and add a trace message `"fell back to rules: <reason>"`.
  - The final `review.rounds` is set.

- [ ] **Step 1: Tests**, with `_provider_post` monkeypatched and counting calls:
  - `test_template_crew_one_round_and_trace`: the trace agents are `["Writer", "Fact-checker"]` and every review has `rounds == 1`.
  - `test_model_crew_revises_once_with_feedback`: the first model draft has an invented sentence, the second is clean. Expect 4 calls, and the revise prompt includes the unsupported line.
  - `test_model_checker_can_only_downgrade`.
  - `test_model_writer_strips_citation_markers`.
  - `test_model_writer_drops_foreign_evidence`.
  - `test_model_failure_falls_back_and_is_traced`.
  - `test_call_budget_never_exceeds_four`.
- [ ] **Step 2:** Run them. Expected: FAIL.
- [ ] **Step 3:** Implement. The writer prompt gets the evidence (id, title, excerpt ≤ 600 chars), valid signals, the top recommendation (product, problem, value, question), the persona role, the channel word limits and the rules: cite evidence ids, no numbers unless verbatim, no person names, subject line for email and follow_up. Response schema: `{"drafts": {"<channel>": {"body": str, "evidence_ids": [str]}}}` for all six channels. The checker prompt gets the lines with their kinds plus the excerpts. Response: `{"lines": [{"index": int, "supported": bool, "reason": str}]}`.
- [ ] **Step 4:** Run `pytest -q`. Expected: all pass.
- [ ] **Step 5:** Commit `feat: writer and fact-checker agent crew with a bounded revision loop`.

### Task 3: Workflow integration

**Files:** Modify `signalops/workflow.py` (StageResult, run_stage, OUTREACH and QUALITY) and `signalops/main.py` (`revise_draft`). Test `tests/test_crew.py` (API).

- [ ] **Step 1: Tests:**
  - `test_demo_run_records_crew_trace`: a demo run's OUTREACH steps have a trace with Writer and Fact-checker, and drafts have `review.lines`.
  - `test_edit_reattributes_lines`: PATCH a draft, appending "We guarantee 50 new customers." Its lines include an `unsupported` line, and no model call is made.
  - `test_live_campaign_uses_model_crew`: with a stub model on the workflow and a live account, OUTREACH calls the model writer.
- [ ] **Step 2:** Run them. Expected: FAIL.
- [ ] **Step 3:** Implement. `StageResult.trace: list[AgentMessage]` is written to `step.trace`. OUTREACH builds the writer and checker: model versions only when `campaign.mode == "live"` and `self.model` is set, otherwise template and rule. It runs `run_crew`, keeps draft ids and versions as `generate_drafts` does, and summarises as `"6 drafts by <writer>; <traced>/<claims> claim lines traced after <rounds> round(s)."`. QUALITY re-runs `verify_draft` (rule-based) and adds a trace entry for Fact-checker (final, rules). `revise_draft` already calls `verify_draft`, which now sets the lines.
- [ ] **Step 4:** Run `pytest -q`. Expected: all pass.
- [ ] **Step 5:** Commit `feat: run the agent crew in the outreach stage and record its trace`.

### Task 4: UI

**Files:** Modify `web/workspace.js` (activity step trace), `web/account.js` (reviewPanel line list), `web/app.css`, `tests/test_browser.py`.

- [ ] **Step 1: Browser test** `test_line_by_line_sources_and_agent_trace`:
  - In the Outreach Studio for the top demo account, the Quality panel shows the heading "Line by line" and the text "claim lines traced". At least one line has the badge "Source", and its link opens evidence.
  - In Activity, expanding an Outreach Generation step shows "Writer" and "Fact-checker".
- [ ] **Step 2:** Run it. Expected: FAIL.
- [ ] **Step 3:** Implement. Each line renders as `<li class="line line-<kind>">` with a badge (Source / Seller claim / Question / No source), the line text, and for evidence a link that triggers the existing `show-evidence` action. The trace renders as an `<ol class="trace">` of "agent · action · detail" rows inside the step `<dl>`.
- [ ] **Step 4:** Run `pytest -q`. Expected: all pass.
- [ ] **Step 5:** Commit `feat: show line-by-line sources and the agent trace`.

### Task 5: Docs and screenshots

**Files:** Modify `README.md`, `ARCHITECTURE.md` and `docs/screenshots/*.png`.

- [ ] **Step 1:** Add the agent crew to "How it works" and to the architecture doc, as a mermaid loop: Writer → Fact-checker → revise ≤ 1 → QUALITY.
- [ ] **Step 2:** Regenerate the screenshots with `SIGNALOPS_SCREENSHOTS=docs/screenshots pytest tests/test_browser.py -q`. Expected: files updated.
- [ ] **Step 3:** Run the full checks and commit `docs: agent crew and fresh screenshots`.
