"""Validated API and workflow records."""

import re
from datetime import UTC, date, datetime
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, field_validator, model_validator

Mode = Literal["demo", "live"]
Channel = Literal["email", "linkedin", "cold_call", "follow_up", "objections", "handoff"]
RunStatus = Literal["queued", "running", "completed", "partial", "failed", "cancelled"]
StepStatus = Literal["running", "completed", "failed", "awaiting_review"]


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class CampaignInput(Record):
    name: str = Field(min_length=1, max_length=100)
    industry: str = Field(default="Any industry", max_length=100)
    geography: str = Field(default="Any geography", max_length=100)
    company_size: str = Field(default="Any size", max_length=60)
    product_focus: str = Field(default="Any product", max_length=100)
    account_limit: int = Field(default=6, ge=1, le=12)
    mode: Mode = "demo"
    companies: list[str] = Field(default_factory=list, max_length=20)
    urls: list[str] = Field(default_factory=list, max_length=20)
    technology_interests: str | list[str] = ""
    objective: str = Field(default="Find accounts worth a discovery conversation", max_length=500)
    seller_profile: str = Field(default="kong", max_length=60)
    agents: list[str] = Field(default_factory=list, max_length=5)  # Scouts that run in this campaign.


class Campaign(CampaignInput):
    id: str
    created_at: str
    is_sample: bool = False
    owner: str | None = None  # Hashed visitor id in public mode; never a raw address.
    workspace_id: str = "default"


class WorkspaceInput(Record):
    name: str = Field(min_length=1, max_length=80)


class CompanyRef(Record):
    name: str
    website: str
    runs_used: int = 0  # Live runs this calendar month, in all its workspaces.
    run_limit: int = 0
    closes_at: str | None = None  # When it and its data are deleted. None while nobody asked for that.


class Workspace(WorkspaceInput):
    id: str
    created_at: str
    campaigns: int = 0
    deletable: bool = True
    role: Literal["owner", "member", "viewer"] = "owner"  # What the caller may do here.
    live_used: int = 0  # Live runs this calendar month.
    live_limit: int | None = None  # The most it may use in a month. None for no limit.
    company: CompanyRef | None = None  # The customer it belongs to, where companies register.
    keep_days: int | None = None  # Campaigns are deleted after this many days without activity. None keeps them.


class ImportInput(Record):
    companies: list[str] = Field(default_factory=list, max_length=20)
    urls: list[str] = Field(default_factory=list, max_length=20)


class Candidate(Record):
    name: str
    domain: str
    industry: str = "Unknown"
    geography: str = "Unknown"
    size: str = "Unknown"
    description: str = "Company profile is unverified."
    reason: str = "Imported by the user."
    origin: str = "Imported"
    urls: list[str] = Field(default_factory=list)


class Evidence(Record):
    id: str
    title: str
    url: str
    excerpt: str
    retrieved_at: str
    source_type: str
    published_at: str | None = None
    simulated: bool = False
    origin: str
    category_hint: str | None = None


SourceKind = Literal["company", "news", "jobs"]


class SourceVisit(Record):
    """One place the agents looked for an account in its latest research. Never any page text."""

    kind: SourceKind
    url: str
    outcome: Literal["read", "nothing", "refused", "failed"]
    detail: str = Field(default="", max_length=300)


class Ground(Record):
    """The sentence a signal rests on, and who found it."""

    evidence_id: str
    quote: str
    found_by: Literal["rule", "model", "rule and model", "sample label", "agent"]


class NearMiss(Record):
    """A sentence that matched a signal and was turned down."""

    category: str
    evidence_id: str
    quote: str
    reason: str


class Finding(Record):
    """What a scout found: words that stand in a stored source."""

    agent_id: str
    version: int
    evidence_id: str
    quote: str
    found_by: Literal["phrase", "model", "phrase and model"]


class ScoutInput(Record):
    """An agent a company makes: what to look for on the pages the Research agent stored."""

    name: str = Field(min_length=2, max_length=60)
    looks_for: str = Field(min_length=5, max_length=300)
    phrases: list[Annotated[str, Field(min_length=3, max_length=60)]] = Field(min_length=1, max_length=10)
    sources: list[SourceKind] = Field(default=["company", "news", "jobs"], min_length=1, max_length=3)
    points: int = Field(default=7, ge=1, le=10)
    topic: str = Field(min_length=3, max_length=60)  # Completes "I saw a public update about your ..."
    why_it_matters: str = Field(min_length=5, max_length=300)
    timing: bool = False  # A reason to write now, rather than a hint of what to sell.
    search: bool = False  # One web search of its own for each account, in live research.


class ScoutChange(Record):
    enabled: bool


class Scout(ScoutInput):
    id: str
    version: int = 1
    enabled: bool = True
    created_at: str
    updated_at: str


class VerdictInput(Record):
    verdict: Literal["right", "wrong"] | None  # None takes the mark back.


class JudgedSentence(Record):
    """A sentence a signal rested on when a person judged it. The page it came from can change later."""

    kind: SourceKind
    title: str
    url: str
    text: str
    by_phrase: bool  # False when only a model found it.


class Verdict(Record):
    """What a person said about a signal, and the sources it cited when they said it."""

    account_id: str
    signal_id: str
    signal: str = ""  # Its name, so the mark can still be explained once the signal is gone.
    agent_id: str  # "signals" for the built-in agent, or a scout's id.
    verdict: Literal["right", "wrong"]
    evidence_ids: list[str]
    # Sources judged wrong for this signal. They stay rejected when a later version of it is marked right.
    rejected: list[str] = Field(default_factory=list)
    sentences: list[JudgedSentence] = Field(default_factory=list)  # For signals a scout found.
    at: str


class ContactSource(Record):
    url: str
    seen_on: str | None = None


class Contact(Record):
    """A person a contact provider named. SignalOps never works out an address by itself."""

    id: str
    account_id: str
    provider: Literal["hunter", "sample"]
    first_name: str = ""
    last_name: str = ""
    title: str = ""
    email: str
    confidence: int | None = Field(default=None, ge=0, le=100)
    verification: Literal["valid", "accept_all", "unknown", "invalid"] = "unknown"
    verified_on: str | None = None
    linkedin: str = ""
    role: str = ""  # The suggested role this person was found for.
    sources: list[ContactSource] = Field(default_factory=list)
    found_at: str
    chosen: bool = False


class Suppression(Record):
    """An address or a domain that must not be contacted."""

    value: str
    added_at: str


class SuppressionInput(Record):
    value: str = Field(min_length=3, max_length=254)


class Signal(Record):
    id: str
    category: str
    evidence_ids: list[str] = Field(min_length=1)
    explanation: str
    relevance: str
    recency: str
    confidence: Literal["High", "Medium", "Low"]
    implication: str
    grounds: list[Ground] = Field(default_factory=list)
    points: int | None = None  # What it adds to the score.
    agent_id: str | None = None  # The scout that found it. None for the built-in rules.
    topic: str = ""  # Set with agent_id: how drafts name it, and whether it is a reason to write now.
    timing: bool = False


class PersonaTemplate(Record):
    role: str
    responsibilities: str
    priorities: str
    concerns: str
    angle: str


class Product(Record):
    id: str
    name: str
    url: str
    description: str
    categories: list[str] = Field(min_length=1)
    problem: str
    value: str
    question: str
    disqualifier: str
    personas: list[PersonaTemplate] = Field(default_factory=list)


class SellerRequest(Record):
    website: str = Field(min_length=3, max_length=200)


class ProductInput(Record):
    """One product in a person's own words: what setup asks for. The rest of the profile gets plain defaults."""

    company: str = Field(min_length=1, max_length=80)
    description: str = Field(min_length=1, max_length=400)
    product: str = Field(min_length=1, max_length=80)
    url: str = Field(min_length=3, max_length=500)
    problem: str = Field(min_length=1, max_length=300)
    value: str = Field(min_length=1, max_length=300)
    buyer: str = Field(min_length=1, max_length=80)
    categories: list[str] = Field(min_length=1, max_length=15)


class SellerProfile(Record):
    id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,59}$")
    name: str
    website: str
    description: str
    exclude_domains: list[str] = Field(default_factory=list)
    discovery_topics: str
    discovery_queries: list[str] = Field(min_length=1)
    competitor_hint: str
    products: list[Product] = Field(min_length=1)
    origin: str | None = None  # Set on profiles generated from a website.
    edited_at: str | None = None  # Set when a person changed the generated draft.


class ProductEdit(Record):
    """A person's corrections to one generated product. The source page cannot change."""

    id: str = Field(min_length=1, max_length=60)
    name: str = Field(min_length=1, max_length=80)
    description: str = Field(min_length=1, max_length=400)
    problem: str = Field(min_length=1, max_length=300)
    value: str = Field(min_length=1, max_length=300)
    question: str = Field(min_length=1, max_length=240)
    disqualifier: str = Field(min_length=1, max_length=240)
    categories: list[str] = Field(min_length=1, max_length=15)
    personas: list[PersonaTemplate] = Field(min_length=1, max_length=3)


class SellerEdit(Record):
    name: str = Field(min_length=1, max_length=80)
    description: str = Field(min_length=1, max_length=400)
    discovery_topics: str = Field(min_length=1, max_length=80)
    competitor_hint: str = Field(min_length=1, max_length=100)
    products: list[ProductEdit] = Field(min_length=1, max_length=4)


class Recommendation(Record):
    product: str
    product_id: str
    url: str
    signal_ids: list[str] = Field(min_length=1)
    problem: str
    value: str
    confidence: Literal["High", "Medium", "Low"]
    questions: list[str]
    disqualifiers: list[str]


class Persona(Record):
    role: str
    responsibilities: str
    priorities: str
    concerns: str
    angle: str
    questions: list[str]


class ScorePart(Record):
    label: str
    points: int = Field(ge=0)
    max: int = Field(gt=0)
    reason: str


LineKind = Literal["evidence", "seller", "ask", "unsupported"]


class LineCheck(Record):
    """Where one line of a draft comes from: a stored source, the seller's own claim, or a question."""

    text: str
    kind: LineKind
    evidence_id: str | None = None
    note: str = ""


class QualityReview(Record):
    status: Literal["pass", "needs_review"]
    score: int = Field(ge=0, le=100)
    issues: list[str]
    evidence_ids: list[str]
    suggestions: list[str]
    lines: list[LineCheck] = Field(default_factory=list)
    rounds: int = 1


MAX_PHRASES = 40


class WritingRules(Record):
    """How a company wants its messages to read. Empty means no rules."""

    avoid: list[Annotated[str, Field(max_length=60)]] = Field(default_factory=list, max_length=MAX_PHRASES)
    email_words: int | None = Field(default=None, ge=30, le=125)  # The most words in an email or follow-up.
    no_exclamation: bool = False

    @field_validator("avoid")
    @classmethod
    def once(cls, value: list[str]) -> list[str]:
        kept: dict[str, str] = {}
        for phrase in (" ".join(item.split()) for item in value):
            if phrase:
                kept.setdefault(phrase.casefold(), phrase)
        return list(kept.values())


class WritingRulesSaved(Record):
    rules: WritingRules
    held: int  # Waiting drafts that break a rule now.


class AgentMessage(Record):
    agent: str
    action: str
    detail: str
    at: str


class DraftEdit(Record):
    body: str = Field(min_length=1, max_length=4000)


class Draft(Record):
    id: str
    account_id: str
    channel: Channel
    body: str
    status: Literal["pending", "approved"]
    evidence_ids: list[str]
    review: QualityReview
    generated_body: str
    version: int = 1
    updated_at: str
    approved_at: str | None = None
    approved_by: str | None = None  # A user's id, or "key:<id>". None on a local install, which has no users.
    # Lines with no source that a person confirmed when approving this version.
    confirmed_lines: list[str] = Field(default_factory=list)


OutcomeKind = Literal["sent", "replied", "meeting", "declined"]
SENT_CHANNELS: tuple[Channel, ...] = ("email", "linkedin", "cold_call", "follow_up")  # The others stay inside the team.


class OutcomeInput(Record):
    """One of four words. What a prospect said, or who they are, is personal data and is not needed to count."""

    kind: OutcomeKind
    version: int  # The draft version on screen. A first record of any other is refused.


class Outcome(Record):
    """What a person says happened to a message that was sent."""

    draft_id: str
    account_id: str
    version: int  # Of the draft, when this was first recorded.
    channel: Channel
    signal: str  # The account's strongest signal at that time, or empty. New research may replace the signals.
    kind: OutcomeKind
    recorded_at: str
    actor: str | None  # As in `Draft.approved_by`. None also for a visitor to the public demo.


class ResultCounts(Record):
    sent: int = 0  # Every record: a reply means the message was sent.
    replied: int = 0  # Any answer: a reply, a meeting or a no.
    meetings: int = 0
    declined: int = 0


class ResultRow(ResultCounts):
    name: str


class Results(ResultCounts):
    approved: int
    by_signal: list[ResultRow]
    by_channel: list[ResultRow]
    simulated: bool  # Everything counted is about fictional companies.


class Action(Record):
    next_step: str
    reason: str
    persona: str | None
    product: str | None
    gaps: list[str]


class AccountSummary(Record):
    id: str
    campaign_id: str
    name: str
    domain: str
    industry: str
    description: str
    mode: Mode
    score: int = Field(default=0, ge=0, le=100)
    priority: Literal["high", "medium", "low"] = "low"
    product: str | None = None
    strongest_signal: str | None = None
    research_status: str = "pending"
    outreach_status: str = "pending"
    created_at: str
    updated_at: str


class Account(AccountSummary):
    geography: str
    size: str
    discovery_reason: str
    origin: str
    urls: list[str]
    evidence: list[Evidence] = Field(default_factory=list)
    signals: list[Signal] = Field(default_factory=list)
    recommendations: list[Recommendation] = Field(default_factory=list)
    personas: list[Persona] = Field(default_factory=list)
    score_breakdown: list[ScorePart] = Field(default_factory=list)
    drafts: list[Draft] = Field(default_factory=list)
    action: Action | None = None
    research_notes: list[str] = Field(default_factory=list)
    visits: list[SourceVisit] = Field(default_factory=list)
    findings: list[Finding] = Field(default_factory=list)
    near_misses: list[NearMiss] = Field(default_factory=list)
    # Monitoring memory: every evidence id each signal has cited, and when the first check happened.
    signal_history: dict[str, list[str]] = Field(default_factory=dict)
    baseline_at: str | None = None
    # Fingerprint of what the drafts were written from; a rerun with the same inputs keeps reviewed drafts.
    drafts_basis: str | None = None


AlertKind = Literal["new_signal", "new_source"]


class ReviewAccount(Record):
    """An account with drafts waiting for a person, and the sources needed to judge them."""

    id: str
    campaign_id: str
    name: str
    domain: str
    mode: Mode
    score: int
    priority: Literal["high", "medium", "low"]
    strongest_signal: str | None
    signals: list[Signal]  # Their grounds say which sentence of a source counts.
    evidence: list[Evidence]
    drafts: list[Draft]


class Alert(Record):
    """Something a watched account did not have at the previous check."""

    id: str
    campaign_id: str
    run_id: str
    account_id: str
    account_name: str
    account_domain: str
    signal_id: str
    category: str
    kind: AlertKind
    evidence_ids: list[str] = Field(min_length=1)
    explanation: str
    created_at: str
    read: bool = False


class WatchInput(Record):
    interval_hours: Literal[1, 24, 168]  # Hourly is for offline demo campaigns only.


class Watch(WatchInput):
    campaign_id: str
    created_at: str
    next_at: str
    last_checked_at: str | None = None
    last_run_id: str | None = None
    skipped_at: str | None = None  # The last check did not run: the workspace had used its live runs for the month.


class CrmSync(Record):
    """One approved draft version sent to the CRM."""

    draft_id: str
    version: int
    account_id: str
    company_id: str
    company_created: bool
    note_id: str
    synced_at: str
    account_key: str | None = None  # Fingerprint of the token used, so a company id is reused only in the same CRM.


class AlertsRead(Record):
    campaign_id: str | None = None


class Step(Record):
    id: str
    name: str
    account_id: str | None
    status: StepStatus
    started_at: str
    finished_at: str | None = None
    duration_ms: int | None = None
    attempts: int = 1
    summary: str = ""
    error: str | None = None
    inputs: dict[str, str | int] = Field(default_factory=dict)
    outputs: dict[str, str | int] = Field(default_factory=dict)
    trace: list[AgentMessage] = Field(default_factory=list)
    agent_id: str | None = None  # The scout whose turn this was.


class Run(Record):
    id: str
    campaign_id: str
    status: RunStatus
    started_at: str
    finished_at: str | None = None
    steps: list[Step] = Field(default_factory=list)
    cancellation_requested: bool = False


class ResetResult(Record):
    campaign_id: str
    run_id: str


def no_webhook() -> dict[str, bool | str | None]:
    return {"configured": False, "last_status": None, "last_at": None}


class Settings(Record):
    mode: Mode
    search_configured: bool
    model_configured: bool
    model: str | None
    limits: dict[str, int]
    products: list[Product]
    sellers: list[SellerProfile]
    signal_types: list[dict[str, str]] = Field(default_factory=list)
    webhook: dict[str, bool | str | None] = Field(default_factory=lambda: no_webhook())
    crm: dict[str, bool | str | None] = Field(default_factory=lambda: no_webhook())
    hunter: dict[str, bool | str | None] = Field(default_factory=lambda: no_webhook())
    integrations_can_store: bool = False  # SIGNALOPS_SECRET_KEY is set, so a workspace can keep its own tokens.
    integrations_need_reentry: bool = False  # Saved under another key: unreadable until saved again.


class IntegrationsInput(Record):
    """Omitted (null) keeps a value; an empty string clears it."""

    webhook_url: str | None = Field(default=None, max_length=500)
    webhook_secret: str | None = Field(default=None, max_length=200)
    hubspot_token: str | None = Field(default=None, max_length=200)
    hunter_key: str | None = Field(default=None, max_length=200)


# ---- People, teams and the audit log -------------------------------------------------------------

Role = Literal["owner", "member", "viewer"]
EMAIL = re.compile(r"[^@\s,;<>\"()\\]+@(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,}", re.IGNORECASE)


def normal_email(value: str) -> str:
    """One spelling for an address, so a person has one account. Raises ValueError when it is not an address."""
    value = value.strip().casefold()
    if len(value) > 254 or not EMAIL.fullmatch(value):
        raise ValueError("Enter an email address, for example name@company.com.")
    return value


Email = Annotated[str, AfterValidator(normal_email)]


class BudgetInput(Record):
    live_limit: int | None = Field(ge=0, le=10_000)


class EmailInput(Record):
    email: Email


class TokenInput(Record):
    token: str = Field(min_length=1, max_length=200)


class NameInput(Record):
    name: str = Field(max_length=80)


class User(Record):
    id: str
    email: str
    name: str = ""
    created_at: str


class Member(Record):
    user_id: str
    email: str
    name: str
    role: Role
    joined_at: str


class RoleInput(Record):
    role: Role


class InvitationInput(RoleInput):
    email: Email


class Invitation(Record):
    id: str
    workspace_id: str
    workspace_name: str
    email: str
    role: Role
    created_at: str
    expires_at: str


class SessionInfo(Record):
    created_at: str
    seen_at: str
    agent: str
    current: bool


class ApiKeyInput(Record):
    name: str = Field(min_length=1, max_length=60)
    role: Literal["member", "viewer"]


class ApiKey(ApiKeyInput):
    id: str
    created_at: str
    used_at: str | None = None


class NewApiKey(ApiKey):
    key: str  # Shown once. Only its hash is stored.


class FeedbackInput(Record):
    body: str = Field(min_length=1, max_length=1000)
    change: bool  # A request for a change holds approval until someone resolves it. A comment does not.


class Feedback(FeedbackInput):
    id: str
    draft_id: str
    version: int  # The draft version it was about.
    author: str
    created_at: str
    resolved_at: str | None = None


class AuditEvent(Record):
    id: int
    at: str
    actor: str
    action: str
    target_id: str
    summary: str


# ---- Companies that register, and their operator ---------------------------------------------------

CompanyStatus = Literal["active", "suspended"]


CompanySize = Literal["1-10", "11-50", "51-200", "201-1000", "1001+"]
OneLine = Annotated[str, AfterValidator(lambda value: " ".join(value.split()))]


class RegisterInput(EmailInput):
    """Also what is stored until the emailed link is used. Everything after the website may be missing there, because the
    registration can be older than the field. The route asks for all of it: see `accounts.missing_details`."""

    company: str = Field(min_length=1, max_length=80)
    website: str = Field(min_length=3, max_length=200)
    name: OneLine = Field(default="", max_length=80)
    industry: OneLine = Field(default="", max_length=80)
    size: CompanySize | Literal[""] = ""
    country: OneLine = Field(default="", max_length=60)
    job_title: OneLine = Field(default="", max_length=80)
    terms: OneLine = Field(default="", max_length=40)  # The version they accepted.
    confirmed: bool = False  # "I am allowed to register this company and am responsible for its account."


class CompanyDetails(Record):
    """What a company says about itself and who is responsible for its account. All empty when it registered before we asked."""

    industry: str = ""
    size: CompanySize | Literal[""] = ""
    country: str = ""
    name: str = ""  # The responsible person's, and their title. Both go when their account is deleted.
    job_title: str = ""
    person_id: str = ""  # Whose account that is.
    confirmed_at: str | None = None  # When the person who registered confirmed that they may.


class TermsAccepted(Record):
    terms_version: str = ""  # "" when the site had no terms at the time.
    terms_accepted_at: str | None = None


class Contract(Record):
    """What a company bought. The operator writes it, and nothing stops by itself when it ends."""

    plan: OneLine = Field(min_length=1, max_length=60)
    starts_on: date
    ends_on: date  # The last day.
    invoice_reference: OneLine = Field(default="", max_length=80)

    @model_validator(mode="after")
    def in_order(self) -> "Contract":
        if self.ends_on <= self.starts_on:
            raise ValueError("The last day must be after the first day.")
        return self


class CloseInput(Record):
    company: str = Field(max_length=80)  # Its name, typed to confirm.


class Closing(Record):
    closes_at: str
    by_operator: bool


class CompanyDetailsAnswer(CompanyDetails, TermsAccepted):
    editable: bool
    company: str = ""
    contract: Contract | None = None  # For the company's owners.
    closes_at: str | None = None
    closed_by_operator: bool = False  # Then only the operator can take it back.


class CompanyDetailsInput(Record):
    industry: OneLine = Field(min_length=1, max_length=80)
    size: CompanySize
    country: OneLine = Field(min_length=1, max_length=60)
    name: OneLine = Field(min_length=1, max_length=80)
    job_title: OneLine = Field(min_length=1, max_length=80)
    person_id: str = Field(min_length=1, max_length=60)


class Company(Record):
    """What the operator sees of a customer: the account, never its work."""

    id: str
    name: str
    website: str
    status: CompanyStatus
    created_at: str
    registered_by: str  # An email address, or "" once that person deleted their account.
    run_limit: int
    runs_used: int  # Live runs this calendar month, in all its workspaces.
    month_cost: float = 0  # Estimated dollars this calendar month.
    people: int
    workspaces: int
    campaigns: int
    accounts: int
    stage: Literal["registered", "product_added", "researching"]
    active_at: str
    plan: str = ""  # From its contract.
    ends_on: str | None = None
    closes_at: str | None = None


class ServiceUse(Record):
    """Live research on the whole server, for the operator."""

    runs_today: int  # This UTC day.
    daily_limit: int
    month_cost: float = 0  # Estimated dollars this UTC month.
    month_budget: float | None = None  # None when there is no limit.


class Measure(Record):
    """One thing measured over the last seven days. See `signalops/measure.py`."""

    name: str
    count: int
    most_within_ms: int | None = None  # 95% took this long or less. None for plain counts, and beyond an hour.


class CompanyMember(Record):
    email: str
    name: str
    role: Role  # Their highest, when they are in several workspaces.
    seen_at: str | None


class CompanyDetail(Company, TermsAccepted):
    members: list[CompanyMember]
    history: list[AuditEvent]
    domains: list[str] = Field(default_factory=list)  # Email domains the operator approved for single sign-on.
    sso_issuer: str = ""
    sso_required: bool = False
    details: CompanyDetails | None = None  # None when it registered before we asked for them.
    contract: Contract | None = None


class CompanyChange(Record):
    status: CompanyStatus | None = None
    run_limit: int | None = Field(default=None, ge=0, le=100_000)

    @model_validator(mode="after")
    def something(self) -> "CompanyChange":
        if self.status is None and self.run_limit is None:
            raise ValueError("Send a status or a run_limit.")
        return self


# ---- Email updates and data retention --------------------------------------------------------------

KEEP_DAYS = (30, 90, 180, 365)


class DigestInput(Record):
    weekly: bool


class DigestSetting(Record):
    weekly: bool
    next_at: str | None


class FirstRun(Record):
    """A person's first run in a workspace, finished: what the one email about it says."""

    email: str
    workspace_id: str
    campaign: str
    status: RunStatus
    researched: int
    ready: int  # Drafts a person can review now.
    held: int  # Accounts with no reason to write yet.


class Change(Record):
    """One alert, without the page text behind it."""

    account: str
    category: str
    kind: AlertKind
    simulated: bool


class DigestSection(Record):
    workspace_id: str
    name: str
    changes: list[Change]
    waiting: int
    live_used: int
    live_limit: int | None
    company_used: int | None  # None where companies do not register.
    company_limit: int | None


class Digest(Record):
    email: str
    since: str
    until: str
    sections: list[DigestSection]  # Workspaces with changes.
    quiet: int  # The person's other workspaces.


class RetentionInput(Record):
    keep_days: Literal[30, 90, 180, 365] | None


class RetentionPreview(Record):
    """What the first pass would delete at a setting nobody has saved yet."""

    keep_days: int
    first_check: str
    campaigns: int
    accounts: int
    drafts: int
    names: list[str]


# ---- Single sign-on ----------------------------------------------------------------------------------

class SsoInput(Record):
    issuer: str = Field(min_length=9, max_length=300)
    client_id: str = Field(min_length=1, max_length=300)
    client_secret: str = Field(default="", max_length=500)  # Empty keeps the saved one.


class SsoChange(Record):
    required: bool | None = None
    role: Literal["viewer", "member"] | None = None  # What someone new joins as.


class DomainInput(Record):
    domain: str = Field(min_length=3, max_length=253)


class SsoConfig(Record):
    """A company's identity provider. `sealed` never leaves the server."""

    company_id: str
    issuer: str
    client_id: str
    sealed: str
    version: str  # Changes with every save, so a sign-in started with older settings cannot finish.
    role: Literal["viewer", "member"]
    required: bool
    proven: bool  # Someone signed in with these settings.


class SsoState(Record):
    """A sign-in on its way to a provider. It holds no secret: see `Sso.start`."""

    browser: str
    company_id: str
    version: str
    token_endpoint: str
    jwks_uri: str
    secret_in_body: bool


# ---- What people see of the agents -------------------------------------------------------------------

class AgentStats(Record):
    """Counted from a workspace's own steps. `turns` is one agent on one account, or on one campaign for discovery."""

    turns: int = 0
    failed: int = 0
    fell_back: int = 0  # A model turn that rules or phrases finished.
    found: int | None = None  # Turns that found something. None for agents that do not look for signals.
    median_ms: int | None = None
    model_calls: int = 0
    tokens: int = 0
    searches: int = 0
    last_at: str | None = None
    right: int | None = None  # Signals people marked. None for agents that do not find signals.
    wrong: int | None = None
    approved: int | None = None  # Drafts people approved. None for agents that do not write.
    unedited: int | None = None


class AgentView(Record):
    key: str
    name: str
    scout: Scout | None = None  # Set on an agent the company made.
    job: str
    reads: str
    grounds: str  # What it bases a result on.
    limits: str
    uses_model: bool
    campaigns: list[str] = Field(default_factory=list)  # For a scout: the names of the campaigns it runs in.
    stats: AgentStats


class AgentTurn(Record):
    account_id: str | None
    account: str
    campaign: str
    status: StepStatus
    summary: str
    error: str | None
    at: str
    duration_ms: int | None
    trace: list[AgentMessage]


class SignalRuleView(Record):
    key: str
    label: str
    points: int
    timing: bool
    implication: str


class AgentDetail(AgentView):
    turns: list[AgentTurn]
    rules: list[SignalRuleView] = Field(default_factory=list)


class Match(Record):
    account_id: str
    account: str
    title: str
    url: str
    quote: str
    reason: str = ""  # Why it was turned down. Empty when it counts.


class ScoutTrial(Record):
    accounts: int
    sources: int  # Stored sources of the kinds the scout reads.
    matches: list[Match]
    turned_down: list[Match]


class MarkResult(Record):
    """What an edited scout does with a signal somebody marked. A right one should be found, a wrong one should not."""

    account_id: str
    account: str
    verdict: Literal["right", "wrong"]
    title: str
    url: str
    quote: str
    finds: bool
    found_before: bool  # Whether the saved version finds it.
    reason: str = ""  # Why it is not found.


class MarkCheck(Record):
    results: list[MarkResult]
    unchecked: int  # Marks made before SignalOps kept their sentences.


class CampaignAgents(Record):
    agents: list[str] = Field(max_length=5)
