"""Persistent, finite campaign orchestration and stage replay."""

import hashlib
import json
import logging
import sqlite3
import threading
import time
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime
from uuid import uuid4

from . import agents, costs, crew, measure, monitor, providers, scouts, style
from .models import Account, AgentMessage, Alert, Campaign, Candidate, Run, RunStatus, Scout, SellerProfile, Step, Verdict, now
from .providers import WORKERS, DemoResearch, LiveResearch, OpenAIClassifier, ProviderError, ResearchProvider
from .store import SERVICE, Store, identifier

LOG = logging.getLogger("signalops.workflow")
CREATED = "Campaign created"
DISCOVERY = "Account Discovery"
RESEARCH = "Company Research"
SIGNALS = "Buying Signal Detection"
PRODUCT = "Product Matching"
PERSONA = "Persona Intelligence"
OUTREACH = "Outreach Generation"
QUALITY = "Quality Verification"
STRATEGY = "Strategy and Prioritization"
HUMAN = "Human Review"
STAGES = (RESEARCH, SIGNALS, PRODUCT, PERSONA, OUTREACH, QUALITY, STRATEGY, HUMAN)


class WorkflowConflict(ValueError):
    """A local operation conflicts with a queued or active campaign run."""


COMPANY_ACTIVE_RUNS = 3  # Waiting or running at once, so one company cannot hold up the rest.


class BudgetReached(Exception):
    """The workspace has used its live runs for the month."""

    def __init__(self, limit: int, company: bool = False) -> None:
        super().__init__((
            f"Your company has used its {limit} live run{'' if limit == 1 else 's'} for this month. They start again next month. "
            "Contact SignalOps if you need more." if limit else "Live research is off for your company. Contact SignalOps.") if company else
            f"This workspace has used this month's limit of {limit} live run{'' if limit == 1 else 's'}. It starts again next month, "
            "or an owner can raise it in Settings." if limit else "Live research is paused for this workspace. An owner can turn it on in Settings.")


class ServiceFull(Exception):
    """The server has started all the live runs it may today. Says nothing about whose they were."""

    def __init__(self) -> None:
        super().__init__("Live research is paused for today. This did not use any of your live runs. Try again after 00:00 UTC, "
                         "or contact SignalOps. Scheduled checks try again by themselves.")


class MoneySpent(ServiceFull):
    """The month's money for live research is spent or promised. Says nothing about how much."""

    def __init__(self) -> None:
        Exception.__init__(self, "Live research is paused for the rest of this month. This did not use any of your live runs. "
                                 "Contact SignalOps if you need it sooner. Scheduled checks try again by themselves.")


class SiteBusy(WorkflowConflict):
    """The site-wide limit of concurrent runs is reached."""


@dataclass
class StageResult:
    summary: str
    outputs: dict[str, int | str] = field(default_factory=dict)
    account: Account | None = None
    candidates: list[Candidate] | None = None
    trace: list[AgentMessage] = field(default_factory=list)
    alerts: list[Alert] = field(default_factory=list)


SAME_SOURCES = "same-sources"


def evidence_fingerprint(account: Account) -> str:
    return hashlib.sha256(json.dumps(sorted((item.id, item.excerpt) for item in account.evidence)).encode()).hexdigest()


def drafts_basis(account: Account, verdicts: Iterable[Verdict] = ()) -> str:
    """Everything the drafts are written from: sources, product hypotheses, roles, what scouts say and what people judged wrong."""
    basis: list = [
        evidence_fingerprint(account),
        [(item.product_id, sorted(item.signal_ids)) for item in account.recommendations],
        [item.role for item in account.personas],
    ]
    found = [(item.id, item.topic, item.points, item.timing, item.explanation) for item in account.signals if item.agent_id]
    if found:  # Left out otherwise, so accounts without scouts keep the fingerprint they were reviewed with.
        basis.append(found)
    rejected = sorted((item.signal_id, item.rejected) for item in verdicts if item.rejected)
    if rejected:
        basis.append(rejected)
    return hashlib.sha256(json.dumps(basis).encode()).hexdigest()


class Workflow:
    def __init__(
        self, store: Store, sellers: dict[str, SellerProfile], live: LiveResearch, model: OpenAIClassifier | None,
        max_concurrent: int = 1,
    ) -> None:
        self.store = store
        self.max_concurrent = max_concurrent
        self.queueing = False  # With companies: a run over the limit waits for its turn instead of being refused.
        self.busy = 0  # Runs being worked on right now, for the measurements.
        self._busy_lock = threading.Lock()
        self.stopping = False  # The server is shutting down: leave what is queued for the next start.
        self.daily_limit: int | None = None  # With companies: live runs a UTC day for the whole server.
        self.budget: int | None = None  # Millionths of a dollar that live research may cost in a UTC month, on the whole server.
        self.sellers = sellers
        self.live = live
        self.model = model
        self.demo = DemoResearch()
        self.live.resolve = self.seller
        # Called after a run that raised monitoring alerts, for example to post them to a webhook.
        self.on_alerts: Callable[[Campaign, list[Alert]], None] | None = None

    def seller(self, campaign: Campaign) -> SellerProfile:
        if campaign.seller_profile in self.sellers:
            return self.sellers[campaign.seller_profile]
        generated = self.store.seller_profile(campaign.seller_profile)
        if generated is None or generated[1] != campaign.workspace_id:
            # Never research for another seller than the one chosen: say so and let the person fix the campaign.
            raise ProviderError("This campaign's seller profile is missing from its workspace. "
                                "Create a new campaign with a profile from this workspace.")
        return generated[0]

    def provider(self, campaign: Campaign) -> ResearchProvider:
        if campaign.mode == "demo":
            return self.demo
        return self.live

    def enqueue(self, campaign_id: str, retry_id: str | None = None) -> Run:
        try:
            with self.store.connect(write=True) as connection:
                campaign = self.store.read_campaign(connection, campaign_id)
                if campaign is None:
                    raise KeyError(campaign_id)
                if campaign.mode == "live":
                    self.live.require_discovery_input(campaign)
                if self.active(connection, campaign_id):
                    raise WorkflowConflict("This campaign is already running. Wait or cancel it before starting it again.")
                company = self.store.company_of(connection, campaign.workspace_id) if self.queueing else None
                if company and self.store.company_active_runs(connection, company) >= COMPANY_ACTIVE_RUNS:
                    raise SiteBusy(f"Your company has {COMPANY_ACTIVE_RUNS} runs waiting or running. Start this one when one of them finishes.")
                if not self.queueing and self.store.active_run_count(connection) >= self.max_concurrent:
                    raise SiteBusy("A campaign is already running. Wait or cancel it before starting another.")
                charged_on = self.spend(connection, campaign.workspace_id) if campaign.mode == "live" else None
                if retry_id:
                    run = self.store.read_run(connection, retry_id)
                    if run is None:
                        raise KeyError(retry_id)
                    latest = self.store.latest_run_id(connection, campaign_id)
                    if run.status not in ("failed", "partial", "cancelled") or latest != retry_id:
                        raise WorkflowConflict("Retry the latest failed or cancelled run, or start a new campaign run.")
                    run.status = "queued"
                    run.finished_at = None
                    run.cancellation_requested = False
                else:
                    run = Run(id=str(uuid4()), campaign_id=campaign_id, status="queued", started_at=now())
                self.store.write_run(connection, run)
                self.store.join_queue(connection, run.id)
                if charged_on:
                    self.store.mark_charged(connection, run.id, charged_on)
                return run
        except sqlite3.IntegrityError as exc:
            raise WorkflowConflict("A campaign is already running. Wait or cancel it before starting another.") from exc

    def spend(self, connection: sqlite3.Connection, workspace_id: str) -> str:
        """Take one live run from the workspace's month and the server's day. A failure later in the same transaction rolls
        both back. Returns the day it was counted on, for `return_live_run`."""
        day = now()[:10]
        used_up = self.store.use_live_run(connection, workspace_id)
        if used_up is not None:
            raise BudgetReached(*used_up)
        if self.daily_limit is not None:
            if self.store.usage(connection, day, SERVICE) >= self.daily_limit:
                raise ServiceFull()
            self.store.add_usage(connection, day, SERVICE)
        if self.budget is not None:
            promised = (self.store.active_live_runs(connection) + 1) * costs.RESERVE
            if self.store.spent(connection, day[:7]) + promised > self.budget:
                raise MoneySpent()
        return day

    def add_spending(self, connection: sqlite3.Connection, workspace_id: str) -> None:
        """Write down what this thread's provider calls cost since the meter started."""
        if (spent := providers.read_spent()) != costs.Spent():
            self.store.add_spending(connection, now()[:10], self.store.company_of(connection, workspace_id) or workspace_id, spent)

    def cancel(self, run_id: str) -> Run:
        with self.store.connect(write=True) as connection:
            run = self.store.read_run(connection, run_id)
            if run is None:
                raise KeyError(run_id)
            if run.status in ("queued", "running"):
                run.cancellation_requested = True
                if run.status == "queued":  # It never started: free its place and return what it was charged.
                    self.store.cancel_queued(connection, run)
                self.store.write_run(connection, run)
            return run

    def active(self, connection: sqlite3.Connection, campaign_id: str | None = None) -> bool:
        return self.store.has_active_run(connection, campaign_id)

    def execute(self, run_id: str) -> None:
        """Run it. When runs queue, one that finds every slot taken stays queued, and each finishing run starts the next."""
        if self._execute(run_id):
            self.drain()

    def drain(self) -> None:
        """Start the oldest queued run, and the next when it ends, until none is left or every slot is taken."""
        while self.queueing and self._execute(None):
            pass

    def _execute(self, wanted: str | None) -> bool:
        """Run one, or the oldest queued. False when there was none to run: already taken, or no slot is free."""
        found = self._take(wanted)
        if found is None:
            return False
        run_id, campaign = found
        started = time.perf_counter()
        with self._busy_lock:
            self.busy += 1
        try:
            if campaign:
                self._work(run_id, campaign)
        finally:
            with self._busy_lock:
                self.busy -= 1
            measure.observe("run", (time.perf_counter() - started) * 1000)
        return True

    def _take(self, wanted: str | None) -> tuple[str, Campaign | None] | None:
        with self.store.connect(write=True) as connection:
            run_id = wanted or self.store.next_queued_run(connection)
            run = self.store.read_run(connection, run_id) if run_id else None
            if run_id is None or run is None or run.status != "queued":
                return None
            if self.queueing and (self.stopping or self.store.running_count(connection) >= self.max_concurrent):
                return None
            campaign = self.store.read_campaign(connection, run.campaign_id)
            run.status = "running"
            self.store.write_run(connection, run)
        if not run.steps:  # A retry keeps the time of its first start, which says nothing about this wait.
            waited = datetime.now(UTC) - datetime.fromisoformat(run.started_at)
            measure.observe("queue_wait", max(0.0, waited.total_seconds() * 1000))
        return run_id, campaign

    def _work(self, run_id: str, campaign: Campaign) -> None:
        try:
            if not self.run_stage(run_id, campaign, CREATED):
                self.finish(run_id, "failed")
                return
            if not self.run_stage(run_id, campaign, DISCOVERY):
                self.finish(run_id, "failed")
                return
            accounts = self.store.accounts(campaign.id)
            with ThreadPoolExecutor(max_workers=WORKERS, thread_name_prefix="signalops-account") as workers:
                outcomes = list(workers.map(lambda item: self.run_account(run_id, campaign, item.id), accounts))
            outcome: RunStatus
            if all(outcomes):
                outcome = "completed"
            elif any(outcomes):
                outcome = "partial"
            else:
                outcome = "failed"
            self.finish(run_id, outcome)
        except Exception as exc:
            LOG.error("Campaign worker stopped unexpectedly (%s).", type(exc).__name__)
            self.finish(run_id, "failed")
        if self.queueing:  # A slow webhook must not keep the next company's run waiting.
            threading.Thread(target=self.report_alerts, args=(run_id, campaign), name="signalops-alerts").start()
        else:
            self.report_alerts(run_id, campaign)

    def report_alerts(self, run_id: str, campaign: Campaign) -> None:
        # Handed over even with no receiver, so a webhook added later never receives old alerts.
        alerts = self.store.take_undelivered(run_id)  # A retried run sends only what it found itself.
        if not alerts or self.on_alerts is None:
            return
        try:
            self.on_alerts(campaign, alerts)
        except Exception as exc:  # Delivery is best effort and never changes the run.
            LOG.warning("Alert delivery failed (%s).", type(exc).__name__)

    def scouts(self, campaign: Campaign) -> list[Scout]:
        """The company's own agents in this campaign, without paused ones."""
        if not campaign.agents:
            return []
        return [item for item in self.store.scouts(campaign.workspace_id) if item.enabled and item.id in campaign.agents]

    def run_account(self, run_id: str, campaign: Campaign, account_id: str) -> bool:
        for stage in STAGES:
            if not self.run_stage(run_id, campaign, stage, account_id):
                return False
            if stage == RESEARCH and not self.finished(run_id, SIGNALS, account_id):  # A scout added before a retry comes too late.
                for scout in self.scouts(campaign):
                    if not self.run_stage(run_id, campaign, "scout:" + scout.id, account_id, scout):
                        return False
        return True

    def finished(self, run_id: str, stage: str, account_id: str) -> bool:
        with self.store.connect() as connection:
            run = self.store.read_run(connection, run_id)
        step_id = identifier(run_id, stage, account_id)
        return run is not None and any(item.id == step_id and item.status == "completed" for item in run.steps)

    def finish(self, run_id: str, outcome: RunStatus) -> None:
        with self.store.connect(write=True) as connection:
            run = self.store.read_run(connection, run_id)
            if run is None:
                return
            run.status = "cancelled" if run.cancellation_requested else outcome
            run.finished_at = now()
            self.store.write_run(connection, run)

    def run_stage(self, run_id: str, campaign: Campaign, stage: str, account_id: str | None = None, scout: Scout | None = None) -> bool:
        step_id = identifier(run_id, stage, account_id or "campaign")
        with self.store.connect(write=True) as connection:
            run = self.store.read_run(connection, run_id)
            if run is None or run.cancellation_requested:
                return False
            prior = next((item for item in run.steps if item.id == step_id), None)
            if prior and prior.status in ("completed", "awaiting_review"):
                return True
            step = Step(
                id=step_id, name=scout.name if scout else stage, agent_id=scout.id if scout else None, account_id=account_id, status="running", started_at=now(),
                attempts=prior.attempts + 1 if prior else 1,
                summary="Fetching public sources." if stage == RESEARCH and campaign.mode == "live" else "",
                inputs={"mode": campaign.mode, "campaign_id": campaign.id, "account_limit": campaign.account_limit},
            )
            if account_id:
                step.inputs["account_id"] = account_id
            if scout:
                step.inputs["agent_version"] = scout.version
            self.store.write_step(connection, run_id, step)
        started = time.perf_counter()
        providers.start_meter()
        try:
            result = self.look(campaign, scout, account_id or "") if scout else self.compute(campaign, stage, account_id, run_id)
            step.duration_ms = round((time.perf_counter() - started) * 1000)
            step.finished_at = now()
            step.summary = result.summary
            step.outputs = {**result.outputs, **providers.read_meter()}
            step.trace = result.trace
            step.status = "awaiting_review" if stage == HUMAN else "completed"
            with self.store.connect(write=True) as connection:
                if result.candidates is not None:
                    count = self.persist_candidates(connection, campaign, result.candidates)
                    step.summary = f"{count} unique account(s) in this campaign."
                    step.outputs["accounts"] = count
                if result.account:
                    self.store.write_account(connection, result.account)
                    if stage in (RESEARCH, OUTREACH, QUALITY):
                        for draft in result.account.drafts:
                            self.store.write_draft(connection, draft)
                if result.alerts:
                    self.store.write_alerts(connection, result.alerts)
                self.store.write_step(connection, run_id, step)
                self.add_spending(connection, campaign.workspace_id)
            return True
        except Exception as exc:
            if isinstance(exc, ProviderError):
                step.error = str(exc)
            else:
                LOG.error("Stage %s failed (%s).", stage, type(exc).__name__)
                step.error = "This stage could not finish. Retry the run after checking inputs and provider settings."
            step.summary = ""
            step.outputs = dict(providers.read_meter())
            step.status = "failed"
            step.duration_ms = round((time.perf_counter() - started) * 1000)
            step.finished_at = now()
            with self.store.connect(write=True) as connection:
                if stage == RESEARCH and account_id:
                    account = self.store.read_account(connection, account_id)
                    if account:
                        account.research_status = "failed"
                        account.research_notes = [step.error]
                        self.store.write_account(connection, account)
                self.store.write_step(connection, run_id, step)
                self.add_spending(connection, campaign.workspace_id)  # Paid for, although it failed.
            return False

    @staticmethod
    def coverage(account: Account) -> tuple[int, int]:
        traced = claims = 0
        for draft in account.drafts:
            done, total = agents.coverage(draft.review.lines)
            traced, claims = traced + done, claims + total
        return traced, claims

    @staticmethod
    def unique_candidates(campaign: Campaign, candidates: list[Candidate]) -> list[Candidate]:
        unique: dict[str, Candidate] = {}
        for candidate in candidates:
            if candidate.domain in unique:
                previous = unique[candidate.domain]
                previous.urls = list(dict.fromkeys([*previous.urls, *candidate.urls]))
            elif len(unique) < campaign.account_limit:
                unique[candidate.domain] = candidate
        return list(unique.values())

    def persist_candidates(self, connection: sqlite3.Connection, campaign: Campaign, candidates: list[Candidate]) -> int:
        count = self.store.account_count(connection, campaign.id)
        for item in candidates:
            account_id = identifier(campaign.id, item.domain)
            account = self.store.read_account(connection, account_id)
            if account:
                account.urls = list(dict.fromkeys([*item.urls, *account.urls]))
            elif count < campaign.account_limit:
                account = Account(
                    id=account_id, campaign_id=campaign.id, name=item.name, domain=item.domain, industry=item.industry,
                    description=item.description, mode=campaign.mode, geography=item.geography, size=item.size,
                    discovery_reason=item.reason, origin=item.origin, urls=item.urls, created_at=now(), updated_at=now(),
                )
                count += 1
            else:
                continue
            self.store.write_account(connection, account)
        return count

    def look(self, campaign: Campaign, scout: Scout, account_id: str) -> StageResult:
        """One scout's turn on one account."""
        account = self.store.account(account_id)
        if account is None:
            raise ProviderError("The selected account no longer exists.")
        model = self.model if campaign.mode == "live" else None
        findings, problem = scouts.look(scout, account.evidence, model)
        account.findings = [item for item in account.findings if item.agent_id != scout.id] + findings
        summary = f"Matching sentences: {len(findings)}. Sources read: {len(scouts.readable(scout, account.evidence))}." if findings else "Found nothing."
        trace = [AgentMessage(agent=scout.name, action="found", detail=item.quote[:300], at=now()) for item in findings]
        outputs: dict[str, int | str] = {"found": len(findings)}
        if problem:
            outputs["fell_back"] = 1
            summary += " Model unavailable. Phrases used."
            trace.append(AgentMessage(agent=scout.name, action="fell back", detail=problem, at=now()))
        return StageResult(summary, outputs, account, trace=trace)

    def compute(self, campaign: Campaign, stage: str, account_id: str | None, run_id: str = "") -> StageResult:
        provider = self.provider(campaign)
        if stage == CREATED:
            return StageResult(f"{campaign.name} is ready for {campaign.mode} research.", {"mode": campaign.mode})
        if stage == DISCOVERY:
            discovered = provider.discover(campaign)
            if campaign.mode == "demo" and not campaign.companies and not campaign.urls:
                focus = campaign.product_focus.casefold()
                product = next((item for item in self.seller(campaign).products if focus in {item.id.casefold(), item.name.casefold()}), None)
                if product:
                    by_domain = {
                        row["domain"]: sum(source[5] in product.categories for source in row["sources"])
                        for row in self.demo.fixtures
                    }
                    discovered.sort(key=lambda item: -by_domain.get(item.domain, 0))
            candidates = self.unique_candidates(campaign, discovered)
            return StageResult(f"{len(candidates)} unique account(s) selected.", {"accounts": len(candidates)}, candidates=candidates)
        account = self.store.account(account_id or "")
        if account is None:
            raise ProviderError("The selected account no longer exists.")
        if stage == RESEARCH:
            before = evidence_fingerprint(account) if account.evidence else None
            asked = self.scouts(campaign)
            try:
                account.evidence, account.research_notes = provider.research(account, asked) if asked else provider.research(account)
            except Exception:
                with self.store.connect(write=True) as connection:  # Where the agents looked matters most when nothing came back.
                    kept = self.store.read_account(connection, account.id)
                    if kept:
                        kept.visits = account.visits
                        self.store.write_account(connection, kept)
                raise
            if account.name == account.domain and campaign.mode == "live":
                account.name = providers.company_name(account.domain, account.evidence)
            account.findings = []
            account.near_misses = []
            unchanged = before == evidence_fingerprint(account)
            if unchanged and account.drafts and account.drafts_basis is None:
                account.drafts_basis = SAME_SOURCES  # Written before fingerprints: unchanged sources are enough.
            account.research_status = "researched"
            account.signals = []
            account.recommendations = []
            account.personas = []
            account.score = 0
            account.priority = "low"
            account.score_breakdown = []
            account.product = None
            account.strongest_signal = None
            account.action = None
            # Unchanged sources keep reviewed drafts; Outreach Generation then confirms nothing else moved.
            for draft in [] if unchanged else account.drafts:
                draft.status = "pending"
                draft.approved_at = draft.approved_by = None
                draft.updated_at = now()
                draft.review.status = "needs_review"
                draft.review.issues = ["Research was refreshed. Regenerate and verify before approving."]
                draft.review.score = 0
            summary = f"{len(account.evidence)} source record(s) collected"
            if account.research_notes:
                summary += f" with {len(account.research_notes)} research note(s)"
            return StageResult(summary + ".", {"evidence_collected": len(account.evidence)}, account)
        if stage == SIGNALS:
            votes = None
            provider_failure = ""
            if campaign.mode == "live" and self.model and account.evidence:
                try:
                    votes = self.model.classify(account.evidence, list(agents.RULES))
                except ProviderError as exc:
                    provider_failure = str(exc)
                    account.research_notes.append(provider_failure)
            account.signals = agents.detect_signals(account, votes, self.scouts(campaign), self.store.verdicts(account.id))
            account.near_misses = agents.near_misses(account)
            alerts = monitor.diff(account, run_id, scouts=self.scouts(campaign))
            summary = f"{len(account.signals)} evidence-backed signal(s)."
            if alerts:
                summary += f" {len(alerts)} change(s) since the last check."
            if provider_failure:
                summary += " Model unavailable. Deterministic classification used."
            return StageResult(summary, {
                "signals": len(account.signals),
                "classifier": "schema-validated model and rules" if votes is not None else "rules",
                "changes": len(alerts), **({"fell_back": 1} if provider_failure else {}),
            }, account, alerts=alerts)
        if stage == PRODUCT:
            account.recommendations = agents.match_products(account, campaign, self.seller(campaign).products)
            return StageResult(
                f"{len(account.recommendations)} product hypothesis(es).",
                {"recommendations": len(account.recommendations)}, account,
            )
        if stage == PERSONA:
            account.personas = agents.recommend_personas(account, self.seller(campaign).products)
            return StageResult(f"{len(account.personas)} role suggestion(s).", {"personas": len(account.personas)}, account)
        if stage == OUTREACH:
            rules = self.store.writing_rules(campaign.workspace_id)
            writer: crew.Writer = crew.TemplateWriter()
            checker: crew.Checker = crew.RuleChecker()
            # Model agents only where research is real and found something to say; demos stay free, and an
            # account without a recommendation gets the template's "research first" note at no cost.
            if campaign.mode == "live" and self.model and account.recommendations:
                writer, checker = crew.ModelWriter(self.model, rules), crew.ModelChecker(self.model)
            basis = drafts_basis(account, self.store.verdicts(account.id))
            if account.drafts and account.drafts_basis in (basis, SAME_SOURCES):
                account.drafts_basis = basis
                note = AgentMessage(agent="Writer", action="kept drafts", at=now(),
                                    detail="Sources, product hypotheses and roles are unchanged, so reviewed drafts were kept.")
                return StageResult(
                    f"Inputs unchanged; kept {len(account.drafts)} reviewed draft(s).",
                    {"drafts": len(account.drafts), "kept": len(account.drafts)}, account, trace=[note],
                )
            account.drafts, trace = crew.run_crew(account, writer, checker, rules=rules)
            account.drafts_basis = basis
            traced, claims = self.coverage(account)
            rounds = max(draft.review.rounds for draft in account.drafts)
            return StageResult(
                f"{len(account.drafts)} unsent drafts written and fact-checked in {rounds} round(s); "
                f"{traced}/{claims} claim lines traced.",
                {"drafts": len(account.drafts), "rounds": rounds, "lines_traced": traced, "claim_lines": claims,
                 **({"fell_back": 1} if any(item.action == "fell back" for item in trace) else {})},
                account, trace=trace,
            )
        if stage == QUALITY:
            rules = self.store.writing_rules(campaign.workspace_id)
            for draft in account.drafts:
                # A person approved that text under the rules of the time, so a new writing rule does not undo it.
                crew.recheck(draft, account, None if draft.status == "approved" else rules)
                # A kept draft can lose its support, for example when a signal is no longer found. Its approval goes with it.
                loose = {line.text for line in draft.review.lines if line.kind == "unsupported"} - set(draft.confirmed_lines)
                if draft.status == "approved" and (loose or draft.review.status != "pass"):
                    draft.status, draft.approved_at, draft.approved_by, draft.confirmed_lines = "pending", None, None, []
                    draft.updated_at = now()
                    style.apply(draft, rules)
            passed = sum(draft.review.status == "pass" for draft in account.drafts)
            traced, claims = self.coverage(account)
            note = AgentMessage(
                agent="Fact-checker", action="final check",
                detail=f"Independent rule check: {passed}/{len(account.drafts)} drafts pass; {traced}/{claims} claim lines traced.",
                at=now(),
            )
            return StageResult(
                f"{passed}/{len(account.drafts)} passed the pre-approval checks; {traced}/{claims} claim lines traced.",
                {"passed": passed, "lines_traced": traced, "claim_lines": claims}, account, trace=[note],
            )
        if stage == STRATEGY:
            account.action = agents.prioritize(account, campaign)
            return StageResult(
                f"{account.score}/100 fit and {account.priority} priority.",
                {"score": account.score, "priority": account.priority}, account,
            )
        return StageResult("Drafts are available for human review.", {"drafts_waiting": len(account.drafts)})
