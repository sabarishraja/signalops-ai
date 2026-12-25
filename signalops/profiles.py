"""Build a seller profile from a company's own public website.

Up to four pages are read: the home page and up to three product pages it links to. The model drafts the profile,
and this module keeps only what the pages support: each product must name a fetched page that contains the
product's name, categories are limited to the known signal types, and search queries come from fixed templates.
"""

import re
import secrets
from typing import Any, Protocol
from urllib.parse import urlsplit, urlunsplit

from .agents import RULES
from .models import Evidence, PersonaTemplate, Product, ProductInput, SellerEdit, SellerProfile, now
from .providers import ProviderError, fetch_page_and_links, normalize_domain, parse_public_url, same_site

MAX_PAGES = 4
MAX_PRODUCTS = 4
PRODUCT_PATH = re.compile(r"/(products?|platform|solutions?|features?|use-cases?|pricing)(?:[/-]|$)", re.I)
QUERY_TEMPLATES = [
    "{who}{where} announce launch of new AI features {topics}",
    "{who}{where} engineering blog {topics}",
    "{who}{where} expanding API platform for partners {topics}",
    "{who}{where} hiring platform engineers {topics}",
    "{who}{where} migrating infrastructure to the cloud {topics}",
]
# One search per signal type the seller's products fit, so a compliance or HR seller searches for its own triggers.
CATEGORY_QUERIES = {
    "ai_launch": "{who}{where} announce launch of new AI features {topics}",
    "ai_hiring": "{who}{where} hiring AI engineers {topics}",
    "platform_hiring": "{who}{where} hiring platform engineers {topics}",
    "ai_scale": "{who}{where} scaling generative AI in production {topics}",
    "api_expansion": "{who}{where} expanding API platform for partners {topics}",
    "developer_platform": "{who}{where} launch developer platform {topics}",
    "microservices": "{who}{where} migrating to microservices {topics}",
    "kubernetes": "{who}{where} adopting Kubernetes {topics}",
    "multi_cloud": "{who}{where} multi-cloud expansion {topics}",
    "modernization": "{who}{where} modernizing legacy systems {topics}",
    "funding": "{who}{where} raises Series A or Series B funding {topics}",
    "leadership": "{who}{where} appoints new chief officer or VP {topics}",
    "compliance": "{who}{where} achieves SOC 2 ISO 27001 or HIPAA compliance {topics}",
    "expansion": "{who}{where} opens new office or expands into new market {topics}",
    "acquisition": "{who}{where} announces acquisition of company {topics}",
}
MAX_QUERIES = 5
LIMITS = {"name": 80, "description": 400, "problem": 300, "value": 300, "question": 240, "disqualifier": 240,
          "role": 80, "responsibilities": 240, "priorities": 200, "concerns": 200, "angle": 240}


class ModelUnavailable(ProviderError):
    """The model call failed; the visitor's input was fine."""


class ProfileModel(Protocol):
    def draft_profile(self, pages: list[Evidence], categories: dict[str, str]) -> dict[str, Any]: ...


def product_links(page_url: str, links: list[str], limit: int = MAX_PAGES - 1) -> list[str]:
    """Same-site links whose path looks like a product, platform, solution, feature or pricing page."""
    found: list[str] = []
    for link in links:
        parts = urlsplit(link)
        if parts.scheme != "https" or not parts.hostname or not same_site(urlsplit(page_url).hostname or "", parts.hostname):
            continue
        if not PRODUCT_PATH.search(parts.path):
            continue
        clean = urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))
        if clean not in found and clean.rstrip("/") != page_url.rstrip("/"):
            found.append(clean)
    return found[:limit]


def _text(value: Any, limit: int) -> str:
    return " ".join(str(value or "").split())[:limit].strip()


def _phrase(value: Any, limit: int) -> str:
    """A model-written phrase that later goes into a prompt or a search query: plain words only."""
    return " ".join(re.sub(r"[^\w\s,&-]", " ", str(value or "")).split())[:limit].strip(" ,-")


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", value.casefold()).strip("-")[:40] or "item"


def _personas(raw: Any) -> list[PersonaTemplate]:
    personas = []
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict):
            continue
        fields = {key: _text(item.get(key), LIMITS[key]) for key in
                  ("role", "responsibilities", "priorities", "concerns", "angle")}
        if all(fields.values()):
            personas.append(PersonaTemplate(**fields))
    return personas[:3]


def _products(raw: Any, pages: list[Evidence]) -> list[Product]:
    products: list[Product] = []
    used: set[str] = set()
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict) or len(products) == MAX_PRODUCTS:
            continue
        source = item.get("source")
        if not isinstance(source, int) or not 0 <= source < len(pages):
            continue
        page = pages[source]
        name = _text(item.get("name"), LIMITS["name"])
        # Grounding: the product must be named on the page the model cited.
        if not name or name.casefold() not in f"{page.title} {page.excerpt}".casefold():
            continue
        categories = [key for key in dict.fromkeys(item.get("categories") or []) if key in RULES]
        personas = _personas(item.get("personas"))
        fields = {key: _text(item.get(key), LIMITS[key]) for key in
                  ("description", "problem", "value", "question", "disqualifier")}
        if not categories or not personas or not all(fields.values()):
            continue
        product_id = _slug(name)
        while product_id in used:
            product_id += "-2"
        used.add(product_id)
        products.append(Product(id=product_id, name=name, url=page.url, categories=categories,
                                personas=personas, **fields))
    return products


def discovery_queries(products: list[Product]) -> list[str]:
    """Searches for the signal types the products fit, most common first, padded with the general templates."""
    counts: dict[str, int] = {}
    for item in products:
        for key in item.categories:
            counts[key] = counts.get(key, 0) + 1
    ranked = sorted(counts, key=lambda key: -counts[key])  # Stable: ties keep the products' own order.
    queries = [CATEGORY_QUERIES[key] for key in ranked if key in CATEGORY_QUERIES]
    queries += [query for query in QUERY_TEMPLATES if query not in queries]
    return queries[:MAX_QUERIES]


def generate_profile(website: str, model: ProfileModel, fetch: Any = None) -> SellerProfile:
    fetch = fetch or fetch_page_and_links
    domain = normalize_domain(website)
    home_url = f"https://{domain}/"
    parse_public_url(home_url)
    home, links = fetch(home_url, "seller-profile", pick=product_links)
    pages = [home]
    for link in links[: MAX_PAGES - 1]:
        try:
            page, _ = fetch(link, "seller-profile")
        except ProviderError:
            continue  # A missing product page is not fatal; the home page still counts.
        pages.append(page)
    categories = {key: rule.label for key, rule in RULES.items()}
    try:
        draft = model.draft_profile(pages, categories)
    except ProviderError as exc:
        raise ModelUnavailable(str(exc)) from exc
    products = _products(draft.get("products"), pages)
    if not products:
        raise NoProducts(
            "No products could be matched to the website's own pages. Try the address of the main product site."
        )
    name = _text(draft.get("name"), LIMITS["name"]) or domain
    topics = _phrase(draft.get("discovery_topics"), 80) or "AI, APIs and platform engineering"
    return SellerProfile(
        id=f"site-{_slug(domain)}-{secrets.token_hex(2)}",
        name=name,
        website=home.url,
        description=_text(draft.get("description"), 400) or f"Products described on {domain}.",
        exclude_domains=[domain],
        discovery_topics=topics,
        discovery_queries=discovery_queries(products),
        competitor_hint=_phrase(draft.get("competitor_hint"), 100) or f"vendors that compete with {_phrase(name, 60)}",
        products=products,
        origin=f"Generated from {len(pages)} public pages of {domain}",
    )


def written_profile(payload: ProductInput) -> SellerProfile:
    """A profile from a person's own answers. Nothing is fetched. The fields setup does not ask about get plain
    defaults that hold for any product, and can be edited afterwards."""
    link = payload.url if "://" in payload.url else "https://" + payload.url
    parse_public_url(link)
    domain = normalize_domain(link)
    unknown = [key for key in payload.categories if key not in RULES]
    if unknown:
        raise EditRejected("Unknown signal type: " + ", ".join(unknown[:3]) + ".")
    buyer = PersonaTemplate(
        role=payload.buyer, responsibilities=f"Owns the work that {payload.product} supports.",
        priorities="Solving the problem without adding work for the team.",
        concerns="The cost and effort of changing what they use today.", angle="Ask how the team handles this today.")
    product = Product(
        id=_slug(payload.product), name=payload.product, url=link, description=payload.description,
        categories=list(dict.fromkeys(payload.categories)), problem=payload.problem, value=payload.value,
        question="How does your team handle this today?",
        disqualifier="The team already has this covered and has no plans to change it.", personas=[buyer])
    return SellerProfile(
        id=f"own-{_slug(payload.company)}-{secrets.token_hex(4)}", name=payload.company, website=f"https://{domain}/",
        description=payload.description, exclude_domains=[domain], discovery_topics=_phrase(payload.product, 80) or domain,
        discovery_queries=discovery_queries([product]), competitor_hint=f"vendors that compete with {_phrase(payload.company, 60)}",
        products=[product], origin="Written by your team")


class NoProducts(ProviderError):
    """The model answered, but none of its products is on the website."""


class EditRejected(ValueError):
    """A person's edit names something the profile cannot hold."""


def apply_edit(profile: SellerProfile, edit: SellerEdit) -> SellerProfile:
    """A person's corrections, held to the same limits as generated text. Products keep their source pages."""
    existing = {item.id: item for item in profile.products}
    unknown = [item.id for item in edit.products if item.id not in existing]
    if unknown:
        raise EditRejected("Products can be changed or removed, not added: " + ", ".join(unknown[:3]) + ".")
    if len({item.id for item in edit.products}) != len(edit.products):
        raise EditRejected("Each product can appear only once.")
    products = []
    for item in edit.products:
        bad = [key for key in item.categories if key not in RULES]
        if bad:
            raise EditRejected("Unknown signal type: " + ", ".join(bad[:3]) + ".")
        personas = [
            PersonaTemplate(**{key: _text(getattr(persona, key), LIMITS[key]) for key in
                               ("role", "responsibilities", "priorities", "concerns", "angle")})
            for persona in item.personas
        ]
        fields = {key: _text(getattr(item, key), LIMITS[key]) for key in
                  ("name", "description", "problem", "value", "question", "disqualifier")}
        if not all(fields.values()) or not all(all(vars(persona).values()) for persona in personas):
            raise EditRejected("Every product and buyer role field needs some text.")
        products.append(existing[item.id].model_copy(update={
            **fields, "categories": list(dict.fromkeys(item.categories)), "personas": personas,
        }))
    topics = _phrase(edit.discovery_topics, 80)
    if not topics:
        raise EditRejected("Discovery topics need plain words.")
    return profile.model_copy(update={
        "name": _text(edit.name, LIMITS["name"]),
        "description": _text(edit.description, 400),
        "discovery_topics": topics,
        "competitor_hint": _phrase(edit.competitor_hint, 100) or profile.competitor_hint,
        "products": products,
        "discovery_queries": discovery_queries(products),
        "edited_at": now(),
    })
