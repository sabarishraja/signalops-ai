# Agent crew: line-by-line source checking with a writer and a fact-checker

Status: decided by the supervisor on the author's instruction to proceed without approval · 2026-12-17

## Why

The positioning is "Every line in your outreach traces to a source." Today that promise is only partly kept:

- Drafts are templates.
- Verification checks references, length, numbers and names. It does not check what each sentence claims, and the README lists claim-level QA as a limitation.

The author asked for multi-agent orchestration if it suits the project. It suits it best where it keeps that promise: one agent writes, an independent agent checks every line against the stored sources, and the two loop until the draft is grounded or the budget runs out. For a GTM Engineer portfolio, this shows bounded and observable agent orchestration, the kind a team would put in production, rather than an open-ended chat agent.

## Goals

1. **Line provenance:** every draft gets a line-by-line attribution. Each line is one of four kinds:
   - `evidence`: it cites a stored source id, with the matching quote.
   - `seller`: it restates the seller profile's product claim, so it's a hypothesis rather than a fact about the account.
   - `ask`: a question or call to action, which makes no claim.
   - `unsupported`.

   Framing lines such as greetings and sign-offs count as `ask`.
2. **Writer ↔ Fact-checker loop:** the OUTREACH stage runs a crew for each account.
   - The **Writer** drafts all six channels.
   - The **Fact-checker** attributes every line and runs the existing `verify_draft` checks.
   - If any line is unsupported, or any critical issue remains, the Writer gets the checker's feedback and revises once. There are at most 2 rounds.
   - The draft from the best round is kept.
3. **Model agents when configured, rule-based agents otherwise:**
   - With no model, the Writer is today's template writer and the Fact-checker is rule-based, so offline demo runs show the same crew and trace.
   - With an OpenAI-compatible model, the Writer is the model. The Fact-checker adds the model as a second vote, which can only mark a line unsupported and never upgrades one.
   - Budget: at most 4 model calls per account (write, check, revise, re-check). Any model failure falls back to the rule-based agent for that step, and the trace notes it.
4. **Agent trace:** each stage can record a list of agent messages: agent, action, detail and time. The Activity page shows them inside the step. Example: "Writer · drafted 6 channels (model) → Fact-checker · 2 lines unsupported in email → Writer · revised → Fact-checker · all lines traced."
5. **Visible in the Outreach Studio:** the Quality panel gets a "Line by line" list. Each line shows its kind as a badge, and evidence lines link to their source. It also shows coverage, such as "5 of 6 lines traced".
6. **Human edits:** editing a draft re-runs the rule-based line attribution only, with no model calls.

## Non-goals

- A free-running supervisor model that chooses stages or tools. The `Workflow` stays the orchestrator.
- Model-driven research, meaning a Researcher agent that picks pages. That can be a later phase.
- New providers, SDKs or frameworks. It uses the existing OpenAI-compatible `_provider_post`.
- Sending outreach.

## Anti-goals

- **Unbounded spend:** more than 4 model calls per account, or loops without a cap.
- **A model marking a line as supported** when the rule-based checker could not match it. The model can only tighten.
- **Breaking the offline demo,** or changing what the existing 74 tests expect from template drafts. Template drafts must come out with every line traced.
- **Model text leaking evidence ids** or markup into the draft body.

## Constraints

- Same stack: Python 3.11, FastAPI, Pydantic, SQLite and vanilla JS.
- Model output is untrusted. It is parsed with Pydantic schemas and length-checked, and it falls back to the rule-based agent on any error.
- Unsupported lines are **warnings**, not approval blockers. Rule-based attribution can misjudge a human's edit, and a person approves every draft anyway. Critical issues from `verify_draft` still block approval, as today.

## Approaches considered

- **A. Bounded writer/checker crew inside the existing workflow (chosen).** It's cheap and testable, keeps every stage traceable, and fixes the known gap in claim checking.
- **B. A supervisor model with tool calls that runs the pipeline.** Rejected: cost and order are unpredictable, it's hard to test deterministically, and it would weaken the traceability that the product sells.
- **C. An external agent framework (LangGraph, CrewAI).** Rejected: a heavy dependency for a two-agent loop, and the app already has persistent orchestration, retries and recovery.

## Design

- `signalops/crew.py`:
  - Protocols `Writer.write(account, seller, feedback) -> dict[channel, (body, evidence_ids)]` and `FactChecker.check(draft, account, seller) -> QualityReview`.
  - Implementations: `TemplateWriter`, `ModelWriter`, `RuleChecker` and `ModelChecker` (a second vote).
  - `run_crew(account, seller, writer, checker, max_rounds=2) -> (drafts, trace)`.
- `agents.attribute_lines(draft, account, products) -> list[LineCheck]` does rule-based attribution:
  - Split the draft into lines and sentences.
  - Questions and short framing lines (greetings, sign-offs, under 4 content words) are `ask`.
  - A sentence that contains a valid signal's topic, or shares at least half its content words with an owned evidence excerpt, is `evidence`.
  - A sentence that shares at least half its content words with a seller product's text (name, description, problem, value, question, disqualifier) is `seller`.
  - Everything else is `unsupported`.
- Models:
  - `LineCheck {text, kind, evidence_id?, note}`.
  - `QualityReview` gains `lines: list[LineCheck] = []` and `rounds: int = 1`.
  - `AgentMessage {agent, action, detail, at}`.
  - `Step` gains `trace: list[AgentMessage] = []`.
  - `StageResult` gains `trace`.
- Workflow: OUTREACH runs the crew. QUALITY keeps its role as the final, independent rule-based verification and attribution, and records a coverage summary.
- `revise_draft` (edit and regenerate) re-attributes with the rule-based checker.
- UI: the Activity step details show the trace, and the Outreach Studio Quality panel shows the line-by-line list.

## Left to the builder

- Exact model prompts and JSON schemas.
- The stop-word list and tokenizer details.
- The CSS for the line badges.
