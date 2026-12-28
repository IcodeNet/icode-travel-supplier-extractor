"""Step 8.3: the build, adapted.

Step 8.2 leaves a signed specification for contracts that price per person by age band. The thin build of Module 4
reads one nightly rate; acme-excursions' contracts give a price for each age band, and a family's price depends on
everyone's age. This step adapts the strict reading of step 4.1 to bands, works out a party's price in code, and runs
the build through the gate, which must pass, over the JSON each recorded reply holds (the reading the model returned,
without the message around it: step 4.2 tests whole replies). Run it with `python -m supplier_extractor.age_bands`.
"""

import json
import re
from datetime import date
from decimal import Decimal, localcontext
from fractions import Fraction
from pathlib import Path

from pydantic import BaseModel, ConfigDict

HERE = Path(__file__).parent / "data" / "age_bands"

FIELDS = ("price_bands", "currency", "cut_off_days", "cancellation")
CURRENCIES = ("EUR", "GBP")
MONEY = re.compile(r"[0-9]+(\.[0-9]{1,2})?")
# The oldest age a band may name, and the longest cut-off in days: the longest a supplier holds seats.
OLDEST = 120
LONGEST_CUT_OFF = 60
BAND_KEYS = {"from_age", "to_age", "price"}


class Band(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    from_age: int
    to_age: int | None
    price: Decimal


class Cancellation(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    free_until_days: int
    charge_percent: int


class Reading(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    price_bands: tuple[Band, ...] | None
    currency: str | None
    cut_off_days: int | None
    cancellation: Cancellation | None


class Output(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    case_id: str
    reading: Reading
    flagged: tuple[str, ...]


class Case(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)

    id: str
    critical: bool
    agreed: Reading


class Spec(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)

    customer: str
    version: int
    pass_mark: Decimal
    signed_off_by: str | None
    signed_on: date | None
    cases: tuple[Case, ...]


def load_spec(path: Path = HERE / "eval-spec.json") -> Spec:
    """The signed specification of step 8.2. Given: nothing to write."""
    data = json.loads(path.read_text(encoding="utf-8"))
    data.pop("_about", None)
    return Spec.model_validate(data)


def recorded(*names: str) -> list[object]:
    """The JSON of the recorded replies with these names, in order. Given: nothing to write."""
    replies = json.loads((HERE / "recorded.json").read_text(encoding="utf-8"))
    return [replies[name] for name in names]


def whole(value: object, low: int, high: int) -> int | None:
    """A whole number from low to high, or None; true and false are not numbers. Given: nothing to write."""
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        return None
    return value


def read_money(value: object) -> Decimal | None:
    """A price written as text, such as "45.00", zero allowed (a child may go free). Given: nothing to write."""
    text = value.strip() if isinstance(value, str) else ""
    return Decimal(text) if MONEY.fullmatch(text) else None


def read_bands(raw: object) -> tuple[Band, ...] | None:
    """A reply's price bands, read strictly, or None when anything does not fit.

    A non-empty list of objects with exactly the keys from_age, to_age and price. from_age is `whole` from 0 to
    OLDEST; to_age is `whole` from from_age to OLDEST, or null for the last band only; price is `read_money`. The
    bands come in age order and meet exactly: each starts the year after the one before ends, with no gap and no
    overlap.
    """
    if not isinstance(raw, list) or not raw:
        return None
    bands: list[Band] = []
    for item in raw:
        if not isinstance(item, dict) or set(item) != BAND_KEYS:
            return None
        start = whole(item["from_age"], 0, OLDEST)
        price = read_money(item["price"])
        if start is None or price is None:
            return None
        if item["to_age"] is None:
            # Open-ended: any band after it cannot meet it, so it can only be the last.
            end = None
        else:
            end = whole(item["to_age"], start, OLDEST)
            if end is None:
                return None
        if bands and bands[-1].to_age != start - 1:
            return None
        bands.append(Band(from_age=start, to_age=end, price=price))
    return tuple(bands)


def read_output(case_id: str, raw: object) -> Output:
    """One reply read strictly, as an Output for the gate. A reply that is not an object gives every field empty.

    price_bands: `read_bands`; currency: one of CURRENCIES exactly; cut_off_days: `whole` from 0 to LONGEST_CUT_OFF;
    cancellation: an object with exactly free_until_days (`whole`, 0 to 365) and charge_percent (`whole`, 0 to 100).
    flagged: every field of FIELDS that is empty, in order.
    """
    data = raw if isinstance(raw, dict) else {}
    cancellation = None
    given = data.get("cancellation")
    if isinstance(given, dict) and set(given) == {"free_until_days", "charge_percent"}:
        free = whole(given["free_until_days"], 0, 365)
        charge = whole(given["charge_percent"], 0, 100)
        if free is not None and charge is not None:
            cancellation = Cancellation(free_until_days=free, charge_percent=charge)
    currency = data.get("currency")
    reading = Reading(
        price_bands=read_bands(data.get("price_bands")),
        currency=currency if currency in CURRENCIES else None,
        cut_off_days=whole(data.get("cut_off_days"), 0, LONGEST_CUT_OFF),
        cancellation=cancellation,
    )
    flagged = tuple(field for field in FIELDS if getattr(reading, field) is None)
    return Output(case_id=case_id, reading=reading, flagged=flagged)


def exact_digits(prices: list[Decimal]) -> int:
    """How many significant digits a sum of the prices needs to be exact.

    A Decimal sum keeps only as many digits as its context allows (28 by default) and rounds the rest. The digits run
    from the highest place any price reaches (`adjusted`, 2 for 150.00) down to the lowest place any price has (its
    exponent, -2 for 150.00), and the sum of n prices is less than n times the largest, so it can need as many extra
    places as n has digits. 1E+30 plus 0.01 needs 30 - (-2) + 1 + 1 = 34.
    """
    if not prices:
        return 1
    top = max(price.adjusted() for price in prices)
    bottom = min(int(price.as_tuple().exponent) for price in prices)
    return top - bottom + 1 + len(str(len(prices)))


def party_price(bands: tuple[Band, ...], ages: list[int]) -> Decimal | None:
    """The price for a party, one person per age: the sum of each person's band price, or None when an age falls
    in no band (a five-year-old on a dive from age 10). An empty party costs 0. The sum is exact, however many digits
    the prices have and however far apart their places are (`exact_digits`)."""
    chosen = []
    for age in ages:
        band = next((b for b in bands if b.from_age <= age and (b.to_age is None or age <= b.to_age)), None)
        if band is None:
            return None
        chosen.append(band.price)
    with localcontext() as exact:
        exact.prec = exact_digits(chosen)
        return sum(chosen, Decimal("0"))


def case_passes(case: Case, output: Output) -> bool:
    """A case passes when every field is as agreed: an agreed value read exactly and not flagged, an agreed empty
    field empty and flagged, never guessed. Given: nothing to write."""
    for field in FIELDS:
        agreed, found = getattr(case.agreed, field), getattr(output.reading, field)
        if agreed is None and (found is not None or field not in output.flagged):
            return False
        if agreed is not None and (found != agreed or field in output.flagged):
            return False
    return True


def gate(spec: Spec, outputs: list[Output]) -> tuple[bool, int, list[str]]:
    """Step 3.3's gate, short: (passed, cases passed, reasons). Every case needs one output; the share passed, as a
    fraction, must reach the pass mark, and every critical case must pass. An output given twice for a case blocks the
    run ("the run gives <id> twice"), so the result never depends on the order of the outputs."""
    given = [output.case_id for output in outputs]
    reasons: list[str] = [f"the run gives {cid} twice" for i, cid in enumerate(given) if cid in given[:i]]
    by_id = {output.case_id: output for output in outputs}
    passed = 0
    for case in spec.cases:
        output = by_id.get(case.id)
        ok = output is not None and case_passes(case, output)
        passed += ok
        if not ok and case.critical:
            reasons.append(f"critical case {case.id} fails")
    if Fraction(passed, len(spec.cases)) < Fraction(spec.pass_mark):
        reasons.insert(0, f"{passed} of {len(spec.cases)} is below the pass mark")
    return not reasons, passed, reasons


if __name__ == "__main__":
    spec = load_spec()
    replies = recorded(*[case.id for case in spec.cases])
    outputs = [read_output(case.id, raw) for case, raw in zip(spec.cases, replies, strict=True)]
    ok, passed, reasons = gate(spec, outputs)
    print(f"{'PASSED' if ok else 'BLOCKED'}: {passed} of {len(spec.cases)}", *reasons, sep="\n")
    family = outputs[1].reading.price_bands
    if family is not None:
        print(f"acme-xs-02 for two adults and children aged 9 and 2: EUR {party_price(family, [40, 38, 9, 2])}")
