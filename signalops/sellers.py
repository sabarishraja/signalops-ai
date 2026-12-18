"""Seller profiles: who is selling, what they sell, and who buys it."""

import json
from functools import lru_cache
from pathlib import Path

from .models import SellerProfile
from .providers import parse_public_url

BUILT_IN = Path(__file__).resolve().parent / "sellers"


def _validate(profile: SellerProfile, source: Path) -> None:
    products = profile.products
    if len({p.id for p in products}) != len(products) or len({p.name for p in products}) != len(products):
        raise ValueError(f"Seller profile {profile.id} ({source.name}) must have unique product IDs and names.")
    parse_public_url(profile.website)
    for product in products:
        parse_public_url(product.url)
    for template in profile.discovery_queries:
        try:
            template.format(who="", where="", topics="")
        except (KeyError, IndexError, ValueError) as exc:
            raise ValueError(
                f"Seller profile {profile.id} ({source.name}) has a discovery query with an unknown placeholder {exc}. "
                "Use only {who}, {where} and {topics}."
            ) from exc


def load_sellers(extra_dir: Path | None = None) -> dict[str, SellerProfile]:
    """Load built-in profiles, then any in extra_dir. Profile ids must be unique."""
    sellers: dict[str, SellerProfile] = {}
    folders = [BUILT_IN, *([extra_dir] if extra_dir else [])]
    for folder in folders:
        for path in sorted(folder.glob("*.json")):
            profile = SellerProfile.model_validate(json.loads(path.read_text(encoding="utf-8-sig")))
            if profile.id in sellers:
                raise ValueError(f"Seller profile id {profile.id} is defined twice ({path.name}).")
            _validate(profile, path)
            sellers[profile.id] = profile
    if not sellers:
        raise ValueError("No seller profiles were found.")
    return sellers


@lru_cache(maxsize=1)
def default_sellers() -> dict[str, SellerProfile]:
    return load_sellers()


def default_seller() -> SellerProfile:
    return default_sellers()["kong"]
