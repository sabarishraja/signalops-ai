"""What live research costs, as an estimate in millionths of a dollar. See docs/superpowers/specs/2026-12-30-phase-1-groundwork-design.md.

Providers bill later and in their own way, so these numbers steer the monthly limit; they are not an invoice. Where
something is unknown the estimate is high, so the limit comes too early rather than too late.
"""

import math
import os
import re
from dataclasses import dataclass

MICROS = 1_000_000  # In a dollar.
RESERVE = 1 * MICROS  # The most one live run is expected to cost.
SEARCH_PRICE = 0.008  # Dollars a search credit. A basic search and a basic extract of up to five pages use one each.
PRICES = {"gpt-4o-mini": (0.15, 0.60)}  # Dollars for a million tokens, in and out.
UNKNOWN = (10.0, 40.0)
SETTINGS = ("SIGNALOPS_PRICE_INPUT", "SIGNALOPS_PRICE_OUTPUT", "SIGNALOPS_PRICE_SEARCH", "SIGNALOPS_MONTHLY_BUDGET")


@dataclass(frozen=True)
class Spent:
    micros: int = 0
    model_calls: int = 0
    searches: int = 0

    def __add__(self, other: "Spent") -> "Spent":
        return Spent(self.micros + other.micros, self.model_calls + other.model_calls, self.searches + other.searches)


def _dollars(name: str) -> float | None:
    value = os.getenv(name, "").strip()
    if not value:
        return None
    try:
        found = float(value)
    except ValueError:
        found = -1
    if not math.isfinite(found) or found < 0:
        raise RuntimeError(f"{name} must be a number of dollars, for example 0.15.")
    return found


def check_settings() -> None:
    """Raises RuntimeError at the start, not in the middle of a run."""
    for name in SETTINGS:
        _dollars(name)


def price(model: str) -> tuple[float, float]:
    """Dollars for a million tokens, in and out. A dated version costs what its model costs."""
    known = PRICES.get(re.sub(r"-\d{4}-\d{2}-\d{2}$", "", model), UNKNOWN)
    paid_in, paid_out = _dollars("SIGNALOPS_PRICE_INPUT"), _dollars("SIGNALOPS_PRICE_OUTPUT")
    return known[0] if paid_in is None else paid_in, known[1] if paid_out is None else paid_out


def is_guess(model: str) -> bool:
    """Nobody said what this model costs, so the high prices for an unknown one are used."""
    return price(model) == UNKNOWN and _dollars("SIGNALOPS_PRICE_INPUT") is None


def model_micros(model: str, tokens_in: int, tokens_out: int) -> int:
    paid_in, paid_out = price(model)
    return math.ceil(tokens_in * paid_in + tokens_out * paid_out)  # Dollars a million is micros for each one.


def search_micros() -> int:
    paid = _dollars("SIGNALOPS_PRICE_SEARCH")
    return math.ceil((SEARCH_PRICE if paid is None else paid) * MICROS)


def monthly_budget() -> int | None:
    """The most to spend in a UTC month, or None for no limit."""
    dollars = _dollars("SIGNALOPS_MONTHLY_BUDGET")
    return None if dollars is None else round(dollars * MICROS)


def shown(micros: int) -> str:
    return f"${micros / MICROS:,.2f}"
