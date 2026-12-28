"""Step 4.1: the extractor's contract.

Module 3 leaves a signed specification and a gate. Module 4 builds the first thing that has to pass it: the supplier
contract and rate extractor. Before any model is called, this step fixes what the extractor hands on. A model's reply
is data from outside the program, so every value it gives is read strictly: money from text into `Decimal`, dates
only in ISO form, numbers in range. A value that does not fit is never guessed or repaired: it becomes empty and
flagged for a person. Run it with `python -m supplier_extractor.contract`.
"""

import json
import re
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict

HERE = Path(__file__).parent / "data" / "contract"

# The six fields the catalogue needs, in its order (step 0.2).
FIELDS = ("nightly_rate", "currency", "season_start", "season_end", "release_days", "cancellation")
CURRENCIES = ("GBP", "EUR")
MONEY = re.compile(r"[0-9]+(\.[0-9]{1,2})?")
ISO_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
# A release period beyond a year is not a release period anyone agreed.
LONGEST_RELEASE = 365


class Cancellation(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    free_until_days: int
    charge_percent: int


class Reading(BaseModel):
    """The six fields of one contract, as the catalogue takes them: None where the value is not known."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    nightly_rate: Decimal | None
    currency: str | None
    season_start: date | None
    season_end: date | None
    release_days: int | None
    cancellation: Cancellation | None


class Terms(BaseModel):
    """What the extractor hands on: the reading, how the rate is charged, the occupancy, and the flagged fields."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    reading: Reading
    rate_basis: Literal["per_unit", "per_person"] | None
    occupancy: int | None
    flagged: tuple[str, ...]


def read_money(value: object) -> Decimal | None:
    """A price from the model, or None. Only text such as "142" or "142.00" (digits, then at most two decimal places)
    is read, as an exact Decimal, and it must be above zero. A number such as 142.0 is refused: a float has already
    rounded the amount."""
    text = value.strip() if isinstance(value, str) else ""
    if not MONEY.fullmatch(text):
        return None
    amount = Decimal(text)
    return amount if amount > 0 else None


def read_date(value: object) -> date | None:
    """A date from the model, or None. Only an ISO date such as "2027-06-01" that is a real day is read: "1/6/27" is
    refused, because day first and month first look the same."""
    text = value.strip() if isinstance(value, str) else ""
    if not ISO_DATE.fullmatch(text):
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def whole(value: object, low: int, high: int) -> int | None:
    """A whole number from low to high, or None. True and False are refused, though Python counts them as numbers.
    Given: nothing to write."""
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        return None
    return value


def read_terms(raw: object) -> Terms:
    """The model's reply, read strictly into Terms. A reply that is not a JSON object gives every field empty.

    - nightly_rate: `read_money`; currency: one of CURRENCIES, exactly; season_start, season_end: `read_date`;
      release_days: `whole` from 0 to LONGEST_RELEASE; cancellation: an object with exactly free_until_days (`whole`,
      0 to LONGEST_RELEASE) and charge_percent (`whole`, 0 to 100).
    - rate_basis: "per_unit" or "per_person", or None; occupancy: `whole` from 1 to 20, or None.
    - flagged: every one of the six FIELDS that is empty, in FIELDS order. Missing, null and unreadable values are all
      empty. Keys the reading does not use are ignored.
    """
    data = raw if isinstance(raw, dict) else {}
    cancellation = None
    given = data.get("cancellation")
    if isinstance(given, dict) and set(given) == {"free_until_days", "charge_percent"}:
        free = whole(given["free_until_days"], 0, LONGEST_RELEASE)
        charge = whole(given["charge_percent"], 0, 100)
        if free is not None and charge is not None:
            cancellation = Cancellation(free_until_days=free, charge_percent=charge)
    currency = data.get("currency")
    reading = Reading(
        nightly_rate=read_money(data.get("nightly_rate")),
        currency=currency if currency in CURRENCIES else None,
        season_start=read_date(data.get("season_start")),
        season_end=read_date(data.get("season_end")),
        release_days=whole(data.get("release_days"), 0, LONGEST_RELEASE),
        cancellation=cancellation,
    )
    basis = data.get("rate_basis")
    return Terms(
        reading=reading,
        rate_basis=basis if basis in ("per_unit", "per_person") else None,
        occupancy=whole(data.get("occupancy"), 1, 20),
        flagged=tuple(field for field in FIELDS if getattr(reading, field) is None),
    )


if __name__ == "__main__":
    replies = json.loads((HERE / "replies.json").read_text(encoding="utf-8"))
    for name, raw in replies.items():
        if name.startswith("_"):
            continue
        terms = read_terms(raw)
        print(f"{name}: flagged {', '.join(terms.flagged) or 'nothing'}")
