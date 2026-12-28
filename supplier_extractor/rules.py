"""Step 4.3: rules in code, and a person for the rest.

Step 4.2 leaves terms read strictly, and a reason for each contract a person must read. Some mistakes no reading can
see: a season that ends before it starts, a rate per person with nobody saying for how many, a currency the supplier is
not paid in. Those are rules, and rules belong in code that tests can check, not in a prompt. This step applies them,
turns a rate per person into the rate per unit the catalogue needs only when the occupancy is stated, and builds the
review queue: every proposed row waits for a person, the riskiest first.
Run it with `python -m supplier_extractor.rules`.
"""

import json
from datetime import date
from decimal import Decimal, localcontext
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict

HERE = Path(__file__).parent / "data" / "rules"

FIELDS = ("nightly_rate", "currency", "season_start", "season_end", "release_days", "cancellation")
# The fields whose mistakes cost money (interview notes N4 and N5, step 1.1): a row with one of them flagged is
# reviewed before the others.
COSTLY_FIELDS = ("release_days", "cancellation")


class Cancellation(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    free_until_days: int
    charge_percent: int


class Reading(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    nightly_rate: Decimal | None
    currency: str | None
    season_start: date | None
    season_end: date | None
    release_days: int | None
    cancellation: Cancellation | None


class Terms(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    reading: Reading
    rate_basis: Literal["per_unit", "per_person"] | None
    occupancy: int | None
    flagged: tuple[str, ...]


class Extraction(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    case_id: str
    supplier: str
    terms: Terms | None
    for_person: str | None


class ReviewItem(BaseModel):
    """One proposed catalogue row in the review queue: the row, what a person must check, and its priority."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    case_id: str
    row: Reading | None
    checks: tuple[str, ...]
    priority: int  # 0: read the whole contract; 1: a costly field to check; 2: another field; 3: approve as read
    approved_by: str | None = None


def unit_rate(rate: Decimal | None, basis: str | None, occupancy: int | None) -> Decimal | None:
    """The rate per unit (room, suite, apartment, villa, studio) per night, or None when it cannot be known.

    per_unit: the rate as read. per_person: the rate times the occupancy, only when the occupancy is stated. No basis,
    or no rate: None.
    """
    if rate is None or basis is None:
        return None
    if basis == "per_unit":
        return rate
    if occupancy is None:
        return None
    # Exactly, whatever the number of digits: Decimal's default context keeps only 28 significant digits.
    with localcontext() as exact:
        exact.prec = len(rate.as_tuple().digits) + len(str(occupancy)) + 1
        return rate * occupancy


def rule_flags(terms: Terms, paid_in: tuple[str, ...]) -> list[tuple[str, str]]:
    """Every rule the terms break, as (field, reason), in FIELDS order:

    - nightly_rate, a rate with no basis: "the contract does not say whether the rate is per person or per unit"
    - nightly_rate, per person with no occupancy: "a rate per person with no occupancy stated"
    - currency, read and not in paid_in: "the supplier is paid in <paid_in, joined with " or ">, not <currency>"; or,
      when paid_in is empty: "the supplier is not on the supplier list"
    - season_end, both dates read and the end not after the start: "the season ends before it starts"
    - release_days, read with both dates, and as long as the season or longer (in days from start to end): "the release
      period is as long as the season"
    A field that is empty already (flagged by step 4.1) breaks no rule here.
    """
    reading = terms.reading
    found: list[tuple[str, str]] = []
    if reading.nightly_rate is not None:
        if terms.rate_basis is None:
            found.append(("nightly_rate", "the contract does not say whether the rate is per person or per unit"))
        elif terms.rate_basis == "per_person" and terms.occupancy is None:
            found.append(("nightly_rate", "a rate per person with no occupancy stated"))
    if reading.currency is not None and not paid_in:
        found.append(("currency", "the supplier is not on the supplier list"))
    elif reading.currency is not None and reading.currency not in paid_in:
        found.append(("currency", f"the supplier is paid in {' or '.join(paid_in)}, not {reading.currency}"))
    start, end = reading.season_start, reading.season_end
    if start is not None and end is not None:
        if end <= start:
            found.append(("season_end", "the season ends before it starts"))
        elif reading.release_days is not None and reading.release_days >= (end - start).days:
            found.append(("release_days", "the release period is as long as the season"))
    return found


def review_queue(extractions: list[Extraction], currencies: dict[str, tuple[str, ...]]) -> list[ReviewItem]:
    """A review item for every extraction, sorted by priority, then by case id. None is approved yet.

    - For a person (step 4.2): row None, checks ("read the contract: <reason>",), priority 0.
    - Otherwise the row is the reading with the nightly rate turned into the unit rate (`unit_rate`). Checks, in
      FIELDS order: "<field>: not read from the contract" for each field step 4.1 flagged, and "<field>: <reason>" for
      each rule broken (`rule_flags`, with the supplier's currencies, or none when the supplier is not listed).
    - Priority 1 when a check names a field in COSTLY_FIELDS, 2 for any other check, 3 when there is none.
    """
    items = []
    for extraction in extractions:
        if extraction.terms is None:
            reason = f"read the contract: {extraction.for_person}"
            items.append(ReviewItem(case_id=extraction.case_id, row=None, checks=(reason,), priority=0))
            continue
        terms = extraction.terms
        found = [(field, "not read from the contract") for field in terms.flagged]
        found += rule_flags(terms, currencies.get(extraction.supplier, ()))
        found.sort(key=lambda check: FIELDS.index(check[0]))
        rate = unit_rate(terms.reading.nightly_rate, terms.rate_basis, terms.occupancy)
        row = terms.reading.model_copy(update={"nightly_rate": rate})
        fields = {field for field, _ in found}
        priority = 1 if fields & set(COSTLY_FIELDS) else 2 if fields else 3
        checks = tuple(f"{field}: {reason}" for field, reason in found)
        items.append(ReviewItem(case_id=extraction.case_id, row=row, checks=checks, priority=priority))
    return sorted(items, key=lambda item: (item.priority, item.case_id))


def load(path: Path = HERE / "extractions.json") -> tuple[list[Extraction], dict[str, tuple[str, ...]]]:
    """The extractions and each supplier's currencies. Given: nothing to write."""
    data = json.loads(path.read_text(encoding="utf-8"))
    extractions = [Extraction.model_validate(item) for item in data["extractions"]]
    return extractions, {entry["supplier"]: tuple(entry["paid_in"]) for entry in data["currencies"]}


if __name__ == "__main__":
    for item in review_queue(*load()):
        rate = item.row.nightly_rate if item.row else None
        print(f"{item.priority} {item.case_id} rate {rate}: {'; '.join(item.checks) or 'approve as read'}")
