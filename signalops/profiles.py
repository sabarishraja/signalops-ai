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
from .models import Evidence, PersonaTemplate, Product, SellerProfile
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
        raise ProviderError(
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
        discovery_queries=QUERY_TEMPLATES,
        competitor_hint=_phrase(draft.get("competitor_hint"), 100) or f"vendors that compete with {_phrase(name, 60)}",
        products=products,
        origin=f"Generated from {len(pages)} public pages of {domain}",
    )
