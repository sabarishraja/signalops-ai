"""Typed business stages and deterministic verification."""

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime

from .models import (
    Account, Action, Campaign, Channel, Draft, Evidence, Ground, LineCheck, NearMiss, Persona, Product,
    QualityReview, Recommendation, Scout, ScorePart, Signal, Verdict, now,
)
from .providers import DEMO_DATE, WANTS_AGENCIES, Classification, is_agency, is_match
from .store import identifier


@dataclass(frozen=True)
class SignalRule:
    label: str
    pattern: str
    points: int
    topic: str
    implication: str
    kind: str = "technical"  # "timing": a business event that says why now, not what to sell.


RULES = {
    "ai_launch": SignalRule("AI product launch", r"\b(?:launch\w*|introduc\w+|announc\w+|unveil\w*|debut\w*|roll\w* out|releas\w+)\b.{0,70}\b(?:AI|generative AI|agents?|agentic|AI-powered|LLMs?)\b", 10,
                            "AI product launch", "AI product growth may increase the need for model access controls."),
    "ai_hiring": SignalRule("AI engineering hiring", r"\b(?:hiring|hire|seeking|open role)\b.{0,45}\b(?:AI|ML|machine learning)\b", 6,
                             "AI engineering hiring", "A new role can indicate investment in AI infrastructure skills."),
    "platform_hiring": SignalRule("Platform engineering hiring", r"\b(?:hiring|hire|seeking|open role)\b.{0,45}\bplatform engineer", 6,
                                   "platform engineering hiring", "A platform team may be taking ownership of shared engineering controls."),
    "ai_scale": SignalRule("Generative AI scaling", r"\b(?:scal\w+|rout\w+)\b.{0,70}\b(?:generative AI|model requests?|multiple models|LLMs?)\b", 9,
                            "work on scaling model traffic", "Additional model traffic may increase usage visibility and routing needs."),
    "api_expansion": SignalRule("API platform expansion", r"\b(?:expan\w+|scal\w+|new partners?)\b.{0,50}\bAPIs?\b", 8,
                                "API platform expansion", "A wider API audience may increase the need for consistent authentication and traffic policies."),
    "developer_platform": SignalRule("Developer platform launch", r"\b(?:launch\w+|announc\w+|introduc\w+)\b.{0,45}\bdeveloper platform\b", 8,
                                     "developer platform work", "A developer platform can create a place to standardize service onboarding."),
    "microservices": SignalRule("Microservices migration", r"\b(?:migrat\w+|mov\w+|transition\w+)\b.{0,90}\bmicroservices\b", 9,
                                "microservices migration", "More independent services may increase the complexity of connectivity and policy."),
    "kubernetes": SignalRule("Kubernetes adoption", r"\b(?:adopt\w+|piloting|roll\w+ out|deploy\w+)\b.{0,55}\bKubernetes\b|\b(?:(?:migrated|moved)\b.{0,70}|(?:migrating|moving) (?:our|its|their|all)\b.{0,60})\bto Kubernetes\b(?=\s*(?:$|[,;:()–—-]|(?:clusters?|with|in|on|and|by|this|last|over|after|while|as|so|because|using|without|across|for|at)\b))", 7,
                             "Kubernetes adoption", "Cluster adoption may change how teams manage service identity and traffic."),
    "multi_cloud": SignalRule("Multi-cloud expansion", r"\b(?:across|support\w+|expand\w+)\b.{0,90}\b(?:multiple cloud providers|multi-cloud)\b", 9,
                              "multi-cloud infrastructure work", "Consistent policies may become harder to enforce across environments."),
    "modernization": SignalRule("Infrastructure modernization", r"\b(?:moderniz\w+|replac\w+)\b.{0,60}\blegacy\b", 7,
                                 "infrastructure modernization", "Moving away from legacy components may expose existing policy or ownership gaps."),
    # Timing signals: business events that open a buying window for most sellers, technical or not.
    "funding": SignalRule("Funding round", r"\b(?:rais(?:ed|es|ing)|closed|closes|secured|secures|announced|announces|completed|completes)\b.{0,60}\b(?:Series [A-H]|seed (?:round|funding)|funding round|growth (?:investment|equity|round)|venture (?:funding|round))\b|\bSeries [A-H]\b.{0,40}\b(?:led by|round|funding)\b", 8,
                          "recent funding round", "New funding often brings hiring plans and new tooling decisions within a few quarters.", "timing"),
    # The title must follow the verb within a few words: "named a Leader by Gartner, says its VP" is not a hire.
    "leadership": SignalRule("New leadership hire", r"\b(?:appoint(?:ed|s)|hired|hires|nam(?:ed|es)|welcom(?:ed|es|ing|e)|join(?:s|ed)|promot(?:ed|es))\s+(?:[\w'’-]+\s+){0,3}?(?:as\s+)?(?:Chief (?:\w+ ){1,3}Officer|C[TIEFORM]O|CISO|VP of \w+|Vice President|Head of \w+)\b", 7,
                             "new leadership hire", "A new leader often reviews vendors and sets new priorities in the first months.", "timing"),
    "compliance": SignalRule("Compliance program", r"\b(?:achieved|achieves|completed|completes|earned|earns|obtained|obtains|received|passed|passes|pursuing|preparing for|working toward\w*)\b.{0,50}\b(?:SOC ?2|ISO ?27001|ISO ?42001|HIPAA|HITRUST|FedRAMP|PCI(?: ?DSS)?|GDPR|CMMC)\b|\b(?:is|are|now|became|become|been)\s+(?:now\s+|fully\s+)*(?:SOC ?2|ISO ?27001|HIPAA|HITRUST|FedRAMP|PCI ?DSS|CMMC)\s+(?:Type (?:I{1,2}|[12])\s+)?(?:certified|compliant|authori[sz]ed)\b", 7,
                             "compliance certification work", "A compliance program usually adds controls, audits and evidence-collection work.", "timing"),
    "expansion": SignalRule("Market expansion", r"\b(?:open(?:s|ed|ing)|launch(?:es|ed|ing)|expand(?:s|ed|ing)|enter(?:s|ed|ing)|establish(?:es|ed|ing))\b.{0,40}\b(?:new (?:office|market|region|headquarters)s?|offices? in|operations in|(?:into|in) (?:Europe|Asia|APAC|EMEA|LATAM|Latin America|North America|Canada|Japan|India|Australia|the (?:US|UK|Middle East)))\b", 6,
                            "expansion into new markets", "New regions and offices tend to bring new teams, vendors and local requirements.", "timing"),
    "acquisition": SignalRule("Acquisition", r"\b(?:acquir(?:ed|es|ing)\b(?!\s+(?:\d[\d,.]*\s*[km]?\s+)?(?:new\s+)?(?:customers|users|clients|talent|subscribers|accounts|leads|data)\b)|(?:completed|completes|announced|announces|closed|closes|finali[sz]ed)\s+(?:the|its|their)\s+acquisition of|agreed to (?:buy|acquire|merge)|merged with)", 7,
                              "recent acquisition", "Integrating an acquired company often forces a review of overlapping systems and vendors.", "timing"),
}
TIMING = frozenset(key for key, rule in RULES.items() if rule.kind == "timing")
EVENTS = TIMING | {"ai_launch", "developer_platform"}  # Things that happen once, so their news goes stale.
OLD_NEWS_DAYS = 365
# What the model is told each category means. A bare name such as "ai_scale" was guessed at.
MEANINGS = {
    "ai_launch": "the company released or announced its own product or feature that uses AI",
    "ai_hiring": "the company has an open role or is hiring for AI or machine learning work",
    "platform_hiring": "the company has an open role or is hiring for platform engineering or infrastructure",
    "ai_scale": "the company itself runs more AI model traffic, routes requests between models, or uses several model providers. Not a product launch",
    "api_expansion": "the company opened, extended or grew the use of its own APIs",
    "developer_platform": "the company launched a platform or portal for developers",
    "microservices": "the company is moving its own systems to microservices",
    "kubernetes": "the company runs, adopts or is moving its own systems to Kubernetes",
    "multi_cloud": "the company runs its own systems on more than one cloud provider",
    "modernization": "the company replaces or modernizes its own old systems. Not a service or product it sells to others",
    "funding": "the company raised money from investors",
    "leadership": "the company appointed or hired a senior leader",
    "compliance": "the company earned or is working toward a security or privacy certification",
    "expansion": "the company opened an office or entered a new market or region",
    "acquisition": "the company bought or merged with another company",
}
# A model's quote must at least mention what its category is about.
SUBJECT = {key: re.compile(pattern, re.I) for key, pattern in {
    "ai_launch": r"\bAI\b|artificial intelligence|machine learning|\bML\b|LLM|GPT|generative|agentic|\bagents?\b|copilot|assistant|chatbot|\bbots?\b",
    "ai_hiring": r"hir(?:e|ing)|recruit|\broles?\b|opening|position|engineer|scientist|\bjoin",
    "platform_hiring": r"hir(?:e|ing)|recruit|\broles?\b|opening|position|engineer|\bjoin",
    "ai_scale": r"^(?=.*(?:\bAI\b|\bmodels?\b|LLM|inference|generative|token))(?=.*(?:\bscal|rout|traffic|volume|request|workload|provider|\bmultiple\b|\bseveral\b|\btwo\b|\bthree\b))",
    "api_expansion": r"\bAPIs?\b|\bSDKs?\b|webhook|endpoint|developer",
    "developer_platform": r"developer|\bSDKs?\b|\bAPIs?\b",
    "microservices": r"micro-?services?|monolith|service-oriented|independent services",
    "kubernetes": r"kubernetes|\bk8s\b|\b(?:EKS|GKE|AKS)\b|containers?\b|clusters?\b",
    "multi_cloud": r"multi-?cloud|hybrid|\bclouds\b|cloud providers|(?:AWS|Azure|GCP|Google Cloud).+(?:AWS|Azure|GCP|Google Cloud)",
    "modernization": r"legacy|moderni[sz]|replac|mainframe|rebuil|rewr|migrat|retir",
    "funding": r"rais|fund|round|\bseries\b|invest|capital|[$€£]",
    "leadership": r"chief|\bC[A-Z]O\b|\bCISO\b|officer|\bVP\b|president|\bhead\b|director|\bleads?\b|leader",
    "compliance": r"\bSOC\b|\bISO\b|HIPAA|HITRUST|FedRAMP|\bPCI\b|GDPR|CMMC|complian|certif|audit|authori[sz]",
    "expansion": r"office|market|region|headquarter|operations|expan|country|countries|\benter|presence|\bopen",
    "acquisition": r"acqui|merg|\bb(?:uy|ought)|purchas",
}.items()}
# A sentence that opens with a large vendor's own news. Partners quote it on their sites.
VENDOR_NEWS = re.compile(
    r"^\W*(?:(?:today|(?:this|last) \w+|in \w+(?: \d{4})?),?\s+)?"
    r"(Microsoft|Google|Amazon|AWS|OpenAI|Anthropic|Salesforce|Apple|Meta|Nvidia|Oracle|SAP|IBM|ServiceNow|Adobe|Databricks|Snowflake|GitHub|Atlassian|Shopify)"
    r"(?:['’]s?\b|\s+(?:Cloud\s+)?(?:(?:has|is|just|recently)\s+)*"
    r"(?:launch|introduc|announc|unveil|releas|roll|debut|rais|acquir|open|expand|appoint|hir|nam)\w*)", re.I)
# Hedged, paused or forecast plans are not initiatives the company has started.
AMBIGUOUS = re.compile(
    r"\b(?:on hold|could|proposed|explor\w+|not|consider\w+|might|cancell?ed|paus\w+|froze|frozen|freez\w+|halt\w*|"
    r"expect\w*|predict\w*|forecast\w*)\b",
    re.I,
)
SAME_NEWS = re.compile(r"\b(?:this|the) (?:new |latest )?(?:release|launch|update|version|announcement|wave)\b", re.I)


# Copy addressed to the reader, or about the vendor's customers, describes no event at the company itself.
ADDRESSED = re.compile(r"\b(?:you|your|yours)\b|\bour (?:customers|clients|users)\b", re.I)


MAX_NEAR_MISSES = 10


def sentences(text: str) -> list[str]:
    return [part.strip() for part in re.split(r"[.!?\n]+", text) if part.strip()]


# Other ways of speaking about what has not happened. "may" is matched in lower case only, because of the month, and
# "we would like to announce" is how some launches start.
UNDECIDED = re.compile(r"\bmay\b|\b(?i:consider|would(?! like to (?:announce|introduce|share|welcome)\b)|plan(?:s|ned|ning)? (?:to|for)|hop(?:e|es|ing) to|aim(?:s|ing)? to|intend(?:s|ing)? to)\b")


YEAR = re.compile(r"\b(?:19|20)\d\d\b")
# A year that dates the event: "acquired by Rackspace in 2011". Not a count, a standard such as ISO 27001:2022, or the
# year a company was founded.
DATED = re.compile(r"(?<!founded )(?<!established )(?<!incorporated )(?<!formed )(?<!started )\b(?:in|during|back in)\s+"
                   r"((?:19|20)\d\d)\b(?=\s*(?:$|[.;:)!?]|,(?!\d)|(?:and|by|for|with|to|after|before|when|as|from|at)\b))", re.I)


def objection(sentence: str, timing: bool) -> str:
    """Why a sentence that matches a signal still does not count. Empty when it does."""
    hedge = AMBIGUOUS.search(sentence) or UNDECIDED.search(sentence)
    if hedge:
        return f"“{hedge.group()}” makes it a plan, a forecast or something that stopped."
    if timing and ADDRESSED.search(sentence):
        return "It speaks to the reader or about customers, not about the company itself."
    dated = [int(year) for year in DATED.findall(sentence)] if timing else []
    last = datetime.now(UTC).year - 1
    if dated and max(map(int, YEAR.findall(sentence))) < last:  # A recent year anywhere leaves it to the reader.
        return f"It is about {max(dated)}, too long ago to be a reason to write now."
    return ""


def fair_sentence(quote: str, text: str, timing: bool) -> str | None:
    """The full sentences around a quote, if they count. "launch a program" must not be cut out of "we may launch a program"."""
    at = text.find(quote)
    while at >= 0:
        start = max((text.rfind(mark, 0, at) for mark in ".!?\n"), default=-1) + 1
        ends = [found for mark in ".!?\n" if (found := text.find(mark, at + len(quote))) >= 0]
        around = text[start:min(ends, default=len(text))]
        if not objection(around, timing):
            return around.strip()
        at = text.find(quote, at + 1)
    return None


def quoted_fairly(quote: str, text: str, timing: bool) -> bool:
    return fair_sentence(quote, text, timing) is not None


def judge(pattern: str, timing: bool, text: str) -> tuple[list[str], list[tuple[str, str]]]:
    """(sentences that count, sentences that match but were turned down, with the reason)."""
    accepted, refused = [], []
    for sentence in sentences(text):
        if re.search(pattern, sentence, re.I):
            reason = objection(sentence, timing)
            if reason:
                refused.append((sentence, reason))
            else:
                accepted.append(sentence)
    return accepted, refused


def _not_theirs(sentence: str, text: str, account: Account) -> str:
    """Why a sentence is another company's news. Empty when it names this one, speaks as "we", or no vendor is behind it.

    "This release adds AI agents" is the vendor's news too when an earlier sentence of the same text opened with it.
    """
    own = {*account.name.casefold().split()[:1], account.domain.split(".")[0].casefold()} - {""}
    if re.search(r"\b(?:we|our)\b", sentence, re.I) or any(name in sentence.casefold() for name in own):
        return ""
    vendor = VENDOR_NEWS.search(sentence)
    if not vendor and SAME_NEWS.search(sentence):
        earlier = sentences(text[:max(text.find(sentence), 0)])
        vendor = next((found for item in earlier if (found := VENDOR_NEWS.search(item)) and _not_theirs(item, "", account)), None)
    return f"It is about {vendor.group(1)}, not {account.name}." if vendor else ""


def _old_news(category: str, source: Evidence, account: Account) -> str:
    """Why a source is too old for this signal. Empty when it is not, or when nobody knows its date."""
    if account.mode == "demo" or category not in EVENTS or not source.published_at:
        return ""
    days = _age(source.published_at, account.mode)
    return f"It was published on {source.published_at[:10]}, too long ago to be a reason to write now." if days and days > OLD_NEWS_DAYS else ""


def _rule_quotes(category: str, source: Evidence, account: Account) -> list[str]:
    rule = RULES[category]
    if _old_news(category, source, account):
        return []
    return [item for item in judge(rule.pattern, rule.kind == "timing", source.excerpt)[0] if not _not_theirs(item, source.excerpt, account)]


def _model_quote_counts(item: Classification, source: Evidence | None, account: Account) -> bool:
    """The quote is in its source, and its whole sentence is neither a plan, old news nor another company's news."""
    if source is None or item.category not in RULES or _old_news(item.category, source, account):
        return False
    around = fair_sentence(item.quote, source.excerpt, item.category in TIMING)
    return around is not None and bool(SUBJECT[item.category].search(around)) and not _not_theirs(around, source.excerpt, account)


def near_misses(account: Account) -> list[NearMiss]:
    """Sentences the rules matched and turned down, where nothing else in that source supports the signal."""
    found = []
    for source in account.evidence:
        for key, rule in RULES.items():
            accepted, refused = judge(rule.pattern, rule.kind == "timing", source.excerpt)
            for sentence in list(accepted):
                reason = _old_news(key, source, account) or _not_theirs(sentence, source.excerpt, account)
                if reason:
                    accepted.remove(sentence)
                    refused.append((sentence, reason))
            if refused and not accepted and not (source.simulated and source.category_hint == key):
                found.append(NearMiss(category=rule.label, evidence_id=source.id, quote=refused[0][0][:350], reason=refused[0][1]))
    return found[:MAX_NEAR_MISSES]


def _age(published_at: str, mode: str) -> int | None:
    try:
        reference = DEMO_DATE if mode == "demo" else datetime.now(UTC).date()
        days = (reference - date.fromisoformat(published_at[:10])).days
        return days if days >= 0 else None
    except ValueError:
        return None


def _judged_wrong(verdicts: Iterable[Verdict]) -> dict[str, set[str]]:
    return {item.signal_id: set(item.rejected) for item in verdicts if item.rejected}


def detect_signals(
    account: Account, classifications: list[Classification] | None = None, scouts: Sequence[Scout] = (),
    verdicts: Iterable[Verdict] = (),
) -> list[Signal]:
    """Signals from the rules, the model's votes and the scouts' findings. Sources a person judged wrong are left out."""
    wrong = _judged_wrong(verdicts)
    by_id = {source.id: source for source in account.evidence}
    quotes: dict[tuple[str, str], str] = {}
    for item in classifications or []:
        if _model_quote_counts(item, by_id.get(item.evidence_id), account):
            quotes.setdefault((item.evidence_id, item.category), item.quote)
    grouped: dict[str, list[Evidence]] = {}
    agreed: set[str] = set()
    model_only: set[str] = set()
    for source in account.evidence:
        if source.simulated:
            categories = [source.category_hint] if source.category_hint in RULES else []
        else:
            by_rule = {key for key in RULES if _rule_quotes(key, source, account)}
            by_model = {key for (evidence_id, key) in quotes if evidence_id == source.id}
            agreed |= by_rule & by_model
            model_only |= by_model - by_rule
            # Rules and model each propose; either is enough because both are tied to the source text.
            categories = [key for key in RULES if key in by_rule | by_model]
        for key in categories:
            grouped.setdefault(key, []).append(source)
    result = []
    for key, sources in grouped.items():
        rule = RULES[key]
        signal_id = identifier(account.id, key)
        sources = [source for source in sources if source.id not in wrong.get(signal_id, ())]
        if not sources:
            continue
        ages = [_age(source.published_at, account.mode) for source in sources if source.published_at]
        days = min((value for value in ages if value is not None), default=None)
        quote = next((quotes[(source.id, key)] for source in sources if (source.id, key) in quotes), None)
        explanation = f"The stored source describes {rule.topic}."
        if quote:
            explanation = f"The source states: “{quote}”"
        high = (account.mode == "demo" and rule.points >= 8) or key in agreed
        result.append(Signal(
            id=signal_id, category=rule.label, evidence_ids=[source.id for source in sources],
            explanation=explanation,
            relevance="Timing trigger" if rule.kind == "timing" else (
                "Direct technical initiative" if rule.points >= 8 else "Supporting context"),
            recency=f"{days} days ago" if days is not None else "Unknown",
            confidence="High" if high else ("Low" if key in model_only - agreed and len(sources) == 1 else "Medium"),
            implication=rule.implication, points=rule.points,
            grounds=[_ground(key, source, quotes.get((source.id, key)), account) for source in sources],
        ))
    result += scout_signals(account, scouts, wrong)
    return sorted(result, key=lambda signal: (-rule_for(signal).points, signal.category))


def _ground(key: str, source: Evidence, voted: str | None, account: Account) -> Ground:
    by_rule = _rule_quotes(key, source, account)
    quote = (by_rule or ([voted] if voted else sentences(source.excerpt)) or [source.excerpt])[0]
    found_by: str = "sample label" if source.simulated else "rule and model" if by_rule and voted else "rule" if by_rule else "model"
    return Ground(evidence_id=source.id, quote=quote[:600], found_by=found_by)  # type: ignore[arg-type]


def scout_signal_id(account_id: str, scout_id: str) -> str:
    return identifier(account_id, "scout", scout_id)


def scout_signals(account: Account, scouts: Sequence[Scout], wrong: dict[str, set[str]]) -> list[Signal]:
    """One signal for each scout that found something. It carries its own points and topic, so later stages need no scout."""
    sources = {item.id: item for item in account.evidence}
    result = []
    for scout in scouts:
        signal_id = scout_signal_id(account.id, scout.id)
        found = [item for item in account.findings if item.agent_id == scout.id and item.evidence_id in sources
                 and item.quote in sources[item.evidence_id].excerpt and item.evidence_id not in wrong.get(signal_id, ())]
        if not found:
            continue
        ages = [_age(sources[item.evidence_id].published_at or "", account.mode) for item in found]
        days = min((value for value in ages if value is not None), default=None)
        agreed = any(item.found_by == "phrase and model" for item in found)
        result.append(Signal(
            id=signal_id, category=scout.name, evidence_ids=[item.evidence_id for item in found],
            explanation=f"The source states: “{found[0].quote}”",
            relevance="Timing trigger" if scout.timing else "Found by your agent",
            recency=f"{days} days ago" if days is not None else "Unknown",
            confidence="High" if agreed else "Low" if len(found) == 1 and found[0].found_by == "model" else "Medium",
            implication=scout.why_it_matters, points=scout.points, agent_id=scout.id, topic=scout.topic, timing=scout.timing,
            grounds=[Ground(evidence_id=item.evidence_id, quote=item.quote, found_by="agent") for item in found],
        ))
    return result


def rule_for(signal: Signal) -> SignalRule:
    if signal.agent_id:
        return SignalRule(signal.category, "", signal.points or 0, signal.topic, signal.implication, "timing" if signal.timing else "technical")
    return next(rule for rule in RULES.values() if rule.label == signal.category)


def _valid_signals(account: Account) -> list[Signal]:
    evidence_ids = {source.id for source in account.evidence}
    categories = {rule.label for rule in RULES.values()}
    return [
        signal for signal in account.signals
        if (signal.agent_id or signal.category in categories) and set(signal.evidence_ids) <= evidence_ids
    ]


def match_products(account: Account, campaign: Campaign, products: list[Product]) -> list[Recommendation]:
    labels = {key: rule.label for key, rule in RULES.items()}
    valid = _valid_signals(account)
    items = []
    for product in products:
        # A scout's signal supports any product: the company chose to look for it.
        support = [signal for signal in valid if signal.agent_id or any(labels.get(key) == signal.category for key in product.categories)]
        if not support:
            continue
        weight = sum(rule_for(signal).points for signal in support)
        if campaign.product_focus.casefold() in {product.name.casefold(), product.id.casefold()}:
            weight += 1
        items.append((weight, Recommendation(
            product=product.name, product_id=product.id, url=product.url, signal_ids=[signal.id for signal in support],
            problem=product.problem, value=product.value,
            confidence="High" if len(support) > 1 and account.mode == "demo" else "Medium",
            questions=[product.question, "When does this become a priority for the team?"],
            disqualifiers=[product.disqualifier],
        )))
    return [item for _, item in sorted(items, key=lambda entry: -entry[0])][:3]


def recommend_personas(account: Account, products: list[Product]) -> list[Persona]:
    roles: list[tuple[str, str, str, str, str]]
    if not account.recommendations:
        roles = [("CTO", "Sets technical direction.", "Clear priorities and ownership.",
                  "Speculative outreach based on limited evidence.", "Confirm who owns platform or AI infrastructure.")]
        question = "Who owns the infrastructure topics described in your public materials?"
    else:
        recommendation = account.recommendations[0]
        product = next((item for item in products if item.id == recommendation.product_id), products[0])
        roles = [(t.role, t.responsibilities, t.priorities, t.concerns, t.angle) for t in product.personas]
        question = recommendation.questions[0]
    return [
        Persona(role=role, responsibilities=ownership, priorities=priorities, concerns=concerns, angle=angle,
                questions=[question, "What would make a follow-up conversation worthwhile?"])
        for role, ownership, priorities, concerns, angle in roles
    ]


def score_account(account: Account, campaign: Campaign) -> list[ScorePart]:
    valid = _valid_signals(account)
    valid_ids = {signal.id for signal in valid}
    best = next(
        (item for item in account.recommendations if set(item.signal_ids) <= valid_ids), None
    )
    supported_ids = {source_id for signal in valid for source_id in signal.evidence_ids}
    ages = [
        _age(source.published_at, account.mode)
        for source in account.evidence if source.id in supported_ids and source.published_at
    ]
    newest = min((age for age in ages if age is not None), default=None)
    recency = 0
    if newest is not None:
        recency = 15 if newest <= 30 else 10 if newest <= 90 else 5 if newest <= 180 else 0
    profile_checks = (
        ("industry", account.industry, campaign.industry, 10),
        ("geography", account.geography, campaign.geography, 7),
        ("company size", account.size, campaign.company_size, 8),
    )
    matched = [label for label, value, target, _ in profile_checks if value != "Unknown" and is_match(value, target)]
    profile = sum(weight for label, _, _, weight in profile_checks if label in matched)
    quality = min(10, 3 * len(account.evidence))
    return [
        ScorePart(label="Target match", points=profile, max=25,
                  reason="Known and in scope: " + ", ".join(matched) if matched else "No known profile fields match."),
        ScorePart(label="Buying-signal strength", points=min(25, sum(rule_for(signal).points for signal in valid)),
                  max=25, reason=f"{len(valid)} distinct evidence-backed signal categories."),
        ScorePart(label="Product relevance", points=min(20, 8 + 4 * len(best.signal_ids)) if best else 0,
                  max=20, reason=f"{best.product} has {len(best.signal_ids)} supporting signal(s)." if best else "No supported product match."),
        ScorePart(label="Signal recency", points=recency, max=15,
                  reason=f"Newest supporting publication is {newest} days old." if newest is not None else "Publication date unknown."),
        ScorePart(label="Evidence quality", points=quality, max=10,
                  reason=f"{len(account.evidence)} traceable source(s), at 3 points per source up to the cap."),
        ScorePart(label="Persona clarity", points=5 if valid and best and account.personas else 0, max=5,
                  reason="A product-backed role is suggested." if valid and best and account.personas else "No evidence-backed role mapping."),
    ]


CHANNELS: tuple[Channel, ...] = ("email", "linkedin", "cold_call", "follow_up", "objections", "handoff")
WORD_LIMITS: dict[Channel, int] = {
    "email": 125, "linkedin": 45, "cold_call": 140, "follow_up": 100, "objections": 180, "handoff": 180,
}
EMAIL = re.compile(r"\b[\w.+-]+@[\w.-]+\.[a-zA-Z]{2,}\b")
PHONE = re.compile(r"(?<!\w)(?:\+?\d[\s().-]*){10,15}(?!\d)")
METRIC = re.compile(r"(?:[$€£]\s*\d[\d,.]*|\b\d[\d,.]*\s*(?:%|percent|[x×]\b|ms\b|million\b|billion\b))", re.I)
NAME = re.compile(r"\b(?:[A-Z][a-z]{2,}(?:[ -][A-Z][a-z]{2,})+|[A-Z]{2,})\b")
GREETING_NAME = re.compile(r"(?m)\b(?:Hi|Dear|Hello)\s+([A-Z][a-z]+)\b")


def _copy(account: Account) -> tuple[dict[Channel, str], list[str], dict[str, list[str]]]:
    """Copy for every channel, the sources they share, and any channel that cites more."""
    signal = None
    recommendation = next(iter(account.recommendations), None)
    if recommendation:
        signal = next((item for item in _valid_signals(account) if item.id in recommendation.signal_ids), None)
    persona = account.personas[0] if account.personas else None
    name = account.name
    if not signal or not recommendation or not persona:
        return ({
            "email": f"Subject: Platform priorities at {name}\n\nHi team,\n\nWould a short conversation about your engineering priorities be useful?",
            "linkedin": f"Hi, I’m interested in learning how {name} prioritizes platform projects. Open to connecting?",
            "cold_call": f"Hi, I was hoping to learn who owns platform engineering at {name}. Is that on your team?",
            "follow_up": f"Subject: Platform priorities at {name}\n\nIs there a better time or team to ask about platform ownership?",
            "objections": f"If {name} has no active project, acknowledge the timing and ask whether closing the loop would help.",
            "handoff": f"{name} needs more source evidence before any product or persona recommendation can be qualified.",
        }, [], {})
    topic = rule_for(signal).topic
    # A business event the product match did not use still tells the account executive why now.
    timing = next((item for item in _valid_signals(account)
                   if item.id != signal.id and rule_for(item).kind == "timing"), None)
    product = recommendation.product
    question = recommendation.questions[0]
    return ({
        "email": (
            f"Subject: {name} and {topic}\n\nHi team,\n\nI saw a public update about your {topic}. "
            f"{recommendation.problem} {product} may help if that is an active priority.\n\n"
            f"{question} Open to a short conversation?"
        ),
        "linkedin": (
            f"Hi, I saw the news about {name}’s {topic}." if rule_for(signal).kind == "timing"
            else f"Hi, I saw {name}’s work on {topic}."
        ) + " I’m curious how your team is approaching it. Open to connecting?",
        "cold_call": (
            f"Hi, I’m reaching out about {name}’s {topic}. Do you have half a minute? "
            f"{recommendation.problem} {question}\n\n"
            "If they engage, ask what is working today and who owns the next decision."
        ),
        "follow_up": (
            f"Subject: Re: {name} and {topic}\n\nHi team,\n\nI wanted to follow up on your {topic}. "
            f"{question} If this is already handled or timing is off, I’m happy to close the loop."
        ),
        "objections": (
            f"{name} · {persona.role}\n\n"
            f"Existing solution: “That makes sense. {question}”\n\n"
            "Timing or budget: “Understood. Is there a milestone that would make this worth revisiting, "
            "or should I close the loop?”\n\n"
            "Migration concern: “Which workloads would you avoid changing first?”"
        ),
        "handoff": (
            f"{name} · {persona.role}\n\nPublic context: {signal.explanation} "
            + (f"Why now: the sources also describe a {rule_for(timing).topic}. " if timing else "")
            + f"Hypothesis: {recommendation.problem} Explore {product}. {question}\n\n"
            f"Disqualifier: {recommendation.disqualifiers[0]} Confirm owner, timing, and current tooling."
        ),
    }, signal.evidence_ids, {"handoff": [*signal.evidence_ids, *(
        [item for item in timing.evidence_ids if item not in signal.evidence_ids] if timing else [])]})


WORD = re.compile(r"[a-z][a-z0-9'’-]{3,}")
LABEL = re.compile(r"^(?:Subject|[A-Z][A-Za-z ]{2,30}):\s+")
STOP = frozenset("""
about after again also been before being both could does doing each from have having here into itself just more most
other over same should some such than that their them then there these they this those through very what when where
which while with would your yours youre we're you're i'm it's that's i’m it’s that’s you’re
""".split())
# Outreach filler: words that frame a message without claiming anything about the account.
FRAMING = frozenset("""
team teams curious approaching open connecting conversation conversations short follow wanted happy close loop time
better priority priorities active engage engages working today owns owner next decision decisions confirm timing
current tooling help hoping learn learning reach reaching thanks thank considering half minute please understood
makes sense milestone revisiting worth instead already handled timing considered public update interested quick
looking forward hearing soon best regards cheers
""".split())

# Words that only say where something was read. They count as nothing beside a name, but alone they still need a source.
REPORTING = frozenset("work working stored source sources describe describes describing noticed read recent site website news page article explore".split())


def split_lines(body: str) -> list[str]:
    """Break a draft into the sentences a reader would check one by one."""
    lines: list[str] = []
    for raw in body.splitlines():
        raw = LABEL.sub("", raw.strip())
        for part in re.split(r"(?<=[.?!])\s+(?!(?<=[A-Z]\.[A-Z]\.\s)[a-z])|(?<=[.?!][”\"])\s+", raw):
            text = part.strip().strip("“”\"").strip()
            text = LABEL.sub("", text).strip("“”\"").strip()
            if text and re.search(r"[A-Za-z]", text):
                lines.append(text)
    return lines


def _words(text: str) -> set[str]:
    return {word.strip("'’-") for word in WORD.findall(text.casefold())} - STOP


def _share(words: set[str], text: str) -> float:
    """Share of a line's substantive words found in a text. One shared word is never enough."""
    words = words - FRAMING
    shared = words & _words(text)
    return len(shared) / len(words) if len(shared) >= 2 else 0.0


def _only_names(name: str, words: set[str], text: str) -> bool:
    """Whether a line says little besides this name. A name alone supports nothing that is added to it."""
    rest = {re.sub("['’]s$", "", word) for word in words} - _words(name) - FRAMING - REPORTING
    return not rest or len(rest & _words(text)) * 2 > len(rest)


def attribute_lines(body: str, account: Account) -> list[LineCheck]:
    """Rule-based attribution of each line. A line with no match is reported, never hidden."""
    sources = {item.id: item for item in account.evidence}
    signals = _valid_signals(account)
    seller_text = " ".join(
        part for item in account.recommendations
        for part in (item.product, item.problem, item.value, *item.questions, *item.disqualifiers)
    )
    names = [item.product for item in account.recommendations] + [item.role for item in account.personas]
    products = {word for item in account.recommendations for word in _words(item.product)}  # Naming it is not repeating the claim.
    own = _words(account.name) | _words(account.domain.split(".")[0])
    result = []
    for text in split_lines(body):
        folded = text.casefold()
        words = _words(text) - own
        if text.endswith("?") or not (words - FRAMING):
            result.append(LineCheck(text=text, kind="ask"))
            continue
        signal = next((item for item in signals if rule_for(item).topic.casefold() in folded and _only_names(
            rule_for(item).topic, words, " ".join(sources[ref].excerpt for ref in item.evidence_ids if ref in sources))), None)
        if signal:
            result.append(LineCheck(text=text, kind="evidence", evidence_id=signal.evidence_ids[0], note=signal.category))
            continue
        best = max(sources.values(), key=lambda item: _share(words, item.excerpt), default=None)
        if best and _share(words, best.excerpt) >= 0.5:
            result.append(LineCheck(text=text, kind="evidence", evidence_id=best.id, note=best.title))
            continue
        if any(name.casefold() in folded and _only_names(name, words, seller_text) for name in names if name) or _share(words - products, seller_text) >= 0.5:
            result.append(LineCheck(text=text, kind="seller", note="Seller hypothesis from the product profile."))
            continue
        result.append(LineCheck(text=text, kind="unsupported", note="No stored source or seller claim matches this line."))
    return result


def coverage(lines: list[LineCheck]) -> tuple[int, int]:
    """(traced, claims): claim lines are everything except questions and framing."""
    claims = [line for line in lines if line.kind != "ask"]
    return sum(line.kind != "unsupported" for line in claims), len(claims)


def verify_draft(draft: Draft, account: Account) -> QualityReview:
    sources = {source.id: source for source in account.evidence}
    evidence = [sources[item] for item in draft.evidence_ids if item in sources]
    issues = []
    corrections = []
    if not draft.body.strip():
        issues.append("Draft has no content.")
        corrections.append("Add draft text before requesting approval.")
    if not draft.evidence_ids or len(evidence) != len(draft.evidence_ids):
        issues.append("Critical: Missing account-owned evidence references.")
        corrections.append("Collect qualifying evidence and regenerate before approval.")
    if len(draft.body.split()) > WORD_LIMITS[draft.channel] or (
        draft.channel == "linkedin" and len(draft.body) > 280
    ):
        issues.append("Critical: Draft exceeds the channel length limit.")
        corrections.append("Shorten the draft to fit the displayed channel.")
    if EMAIL.search(draft.body) or PHONE.search(draft.body):
        issues.append("Critical: Draft contains a possible email address or phone number.")
        corrections.append("Remove personal contact information.")
    support = " ".join(source.excerpt for source in evidence)
    if any(match.group().casefold() not in support.casefold() for match in METRIC.finditer(draft.body)):
        issues.append("Critical: A numeric performance or financial claim has no literal support.")
        corrections.append("Remove the number or confirm it with a suitable source before using it.")
    established = " ".join([
        draft.generated_body, account.name, support, *[source.title for source in evidence],
        *[item.product for item in account.recommendations],
        *[item.role for item in account.personas],
    ]).casefold()
    entities = [*NAME.findall(draft.body), *GREETING_NAME.findall(draft.body)]
    unsupported = [name for name in dict.fromkeys(entities) if name.casefold() not in established]
    if unsupported:
        issues.append("Critical: Possible unsupported named entity: " + ", ".join(unsupported[:4]) + ".")
        corrections.append("Remove names or organizations that the evidence does not establish.")
    if draft.channel in ("email", "follow_up") and not re.match(r"^Subject:\s+\S", draft.body):
        issues.append("Critical: Email subject is missing.")
        corrections.append("Begin with a Subject: line.")
    lines = attribute_lines(draft.body, account)
    untraced = sum(line.kind == "unsupported" for line in lines)
    if untraced:
        corrections.append(f"{untraced} line(s) have no traceable source. Cite a source or remove them.")
    if not issues:
        corrections.append("Read the source and confirm the hypothesis, recipient role, and tone before sharing.")
    return QualityReview(
        status="needs_review" if issues else "pass", score=max(0, 100 - 25 * len(issues)),
        issues=issues, evidence_ids=[source.id for source in evidence], suggestions=corrections, lines=lines,
    )


def template_copy(account: Account) -> dict[Channel, tuple[str, list[str]]]:
    copy, refs, extra = _copy(account)
    return {channel: (copy[channel], list(extra.get(channel, refs))) for channel in CHANNELS}


def generate_drafts(account: Account) -> list[Draft]:
    return build_drafts(account, template_copy(account))


def build_drafts(account: Account, written: dict[Channel, tuple[str, list[str]]]) -> list[Draft]:
    """Turn written copy into versioned drafts. Every channel must be present."""
    previous = {item.channel: item for item in account.drafts}
    drafts = []
    for channel in CHANNELS:
        prior = previous.get(channel)
        body, refs = written[channel]
        draft = Draft(
            id=identifier(account.id, channel), account_id=account.id, channel=channel,
            generated_body=body, body=body, status="pending", evidence_ids=refs,
            version=prior.version + 1 if prior else 1, updated_at=now(),
            review=QualityReview(status="needs_review", score=0, issues=[], evidence_ids=[], suggestions=[]),
        )
        drafts.append(draft)
    return drafts


def prioritize(account: Account, campaign: Campaign) -> Action:
    account.score_breakdown = score_account(account, campaign)
    account.score = sum(part.points for part in account.score_breakdown)
    account.priority = "high" if account.score >= 75 else "medium" if account.score >= 50 else "low"
    product = account.recommendations[0].product if account.recommendations else None
    persona = account.personas[0].role if account.personas and product else None
    signal = next(iter(_valid_signals(account)), None)
    account.product = product
    account.strongest_signal = signal.category if signal else None
    gaps = [
        "Confirm current tooling, business impact, ownership, and timing.",
        "Validate the suggested role and whether there is an active project.",
    ]
    rival = account.mode == "live" and not WANTS_AGENCIES.search(campaign.industry) and any(
        is_agency(account.name, item.excerpt) for item in account.evidence)
    if rival:
        gaps.insert(0, "Check that this company buys what you sell. Its sources call it an agency, a consultancy or a development firm.")
    if account.mode == "demo":
        gaps.insert(0, "Replace simulated sources with authorized public evidence before outreach.")
    if not signal:
        return Action(
            next_step="Research first", reason="No stored evidence establishes a qualifying initiative or business event.",
            persona=None, product=None, gaps=["Collect a relevant company source.", *gaps],
        )
    return Action(
        next_step="Check that it buys, not competes" if rival else "Review first-touch draft" if account.priority == "high" else "Confirm fit before outreach",
        reason=f"{signal.category} is supported by {len(signal.evidence_ids)} stored source(s) and informs the fit score.",
        persona=persona, product=product, gaps=gaps,
    )
