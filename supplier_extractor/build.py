"""Step 4.5: the gate on every change.

Steps 4.1 to 4.4 build the extractor's parts: a strict reading, a model call with one repair, rules in code and a
careful load. Nothing yet says whether the build as a whole is good enough. That is what Module 3's signed
specification and gate are for. This step runs the build over the golden set, scores it with step 3.3's gate, writes
the gate report that the contracts lead accepts the build on (the thin build's artefact in step 0.1's map), and
refuses an acceptance the gate does not support. The model is played by recorded replies. Run it with
`python -m supplier_extractor.build`.
"""

import json
import re
from datetime import date
from decimal import Decimal, localcontext
from fractions import Fraction
from pathlib import Path
from typing import Literal

import anthropic
import httpx2
from anthropic.types import Message
from pydantic import BaseModel, ConfigDict, StrictInt

HERE = Path(__file__).parent / "data" / "build"
FIELDS = ("nightly_rate", "currency", "season_start", "season_end", "release_days", "cancellation")
CURRENCIES = ("GBP", "EUR")
MONEY = re.compile(r"[0-9]+(\.[0-9]{1,2})?")
ISO_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
LONGEST_RELEASE = 365
SIGNER = "contracts lead"
TODAY = date(2027, 1, 22)
MODEL = "claude-haiku-5-5"
MAX_TOKENS = 400
SYSTEM = (
    "You read supplier contracts for acme-travel, a tour operator. Answer with one JSON object only, with the keys "
    'nightly_rate (text such as "142.00"), currency ("GBP" or "EUR"), season_start and season_end (YYYY-MM-DD), '
    'release_days (a whole number), cancellation ({"free_until_days": n, "charge_percent": n}), rate_basis '
    '("per_unit" or "per_person") and occupancy (a whole number, or null). Use null for anything the contract does '
    "not state. Never guess a value."
)
REPAIR = "Your reply was not a JSON object. Answer with the JSON object only, and nothing else."
# Each golden-set supplier's currencies, from acme-travel's supplier list: the same list as step 4.3's, and the one the
# golden set the contracts lead signed agrees with.
PAID_IN = {
    "Acme Harbour Hotel, Rhodes Town": ("GBP",),
    "Acme Olive Grove Suites, Lindos": ("GBP", "EUR"),
    "Acme Cliffside Apartments, Kallithea": ("GBP", "EUR"),
    "Acme Old Town Rooms, Rhodes Town": ("GBP",),
    "Acme Bay Villas, Pefkos": ("GBP",),
    "Acme Hillside Studios, Faliraki": ("GBP", "EUR"),
}
# The role that accepts a build on its gate report (step 0.1: the thin build is the contracts lead's to sign off).
ACCEPTOR = "contracts lead"

# Given: the parts of steps 3.3, 4.2 and 4.3, as they are.


class Cancellation(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    free_until_days: int
    charge_percent: int


class Reading(BaseModel):
    """The agreed reading of one contract: None where the contract does not state the field."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    nightly_rate: Decimal | None
    currency: str | None
    season_start: date | None
    season_end: date | None
    release_days: int | None
    cancellation: Cancellation | None


class Case(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str
    supplier: str
    text: str
    traps: tuple[str, ...]
    critical: bool
    agreed: Reading


class Spec(BaseModel):
    """The evaluation specification: its version, the criteria it measures, the pass mark, the sign-off and cases."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    customer: str
    version: int
    criteria: tuple[str, ...]
    pass_mark: float
    prepared_on: date
    signed_off_by: str | None
    signed_on: date | None
    cases: tuple[Case, ...]


class Output(BaseModel):
    """What the build read from one case, and the fields it flagged for a person."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    case_id: str
    terms: Reading
    flagged: tuple[str, ...] = ()


class Run(BaseModel):
    """One run of a build over the golden set, with the specification version it was scored against."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    customer: str
    build: str
    spec_version: StrictInt  # a whole number: "2" or 1.5 is refused
    outputs: tuple[Output, ...]


class Gate(BaseModel):
    """The gate's result: passed only when there are no reasons."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    passed: bool
    cases_passed: int
    cases: int
    reasons: tuple[str, ...]


def field_ok(agreed: object, found: object, flagged: bool) -> bool:
    """Step 0.2's rule for one field: a stated field has its agreed value and is not flagged; a field the contract
    does not state is empty and flagged. Given: nothing to write."""
    if agreed is None:
        return found is None and flagged
    return found == agreed and not flagged


def failed_fields(case: Case, output: Output | None) -> list[str]:
    """Step 3.3: the fields of one case that fail. Given: nothing to write."""
    if output is None:
        return ["no output"]
    return [
        field
        for field in FIELDS
        if not field_ok(getattr(case.agreed, field), getattr(output.terms, field), field in output.flagged)
    ]


def percent(part: int, whole: int) -> int:
    """A whole percentage, halves rounded up; 0 when whole is 0. Given: nothing to write."""
    return (200 * part + whole) // (2 * whole) if whole else 0


def gate(spec: Spec, run: Run, today: date = TODAY) -> Gate:
    """Step 3.3's gate. Given: nothing to write. The reasons, in this order:

    - Not signed off by SIGNER on a date: "the specification is not signed off by the contracts lead on a date"
    - Signed before it was prepared: "the specification is signed before it was prepared"
    - Prepared or signed after TODAY: "the specification is dated after today, <TODAY>"
    - A pass mark not above 0.5 and at most 1: "the pass mark must be above 0.5 and at most 1"
    - No critical case: "the specification has no critical case"
    - Each case id listed again, in case order: "the specification lists <id> twice"
    - A run for another customer: "the run is for <run customer>; the specification is for <customer>"
    - A run scored against another version: "the run used version <n> of the specification; it is version <m>"
    - Each output id given again, in run order: "the run gives <id> twice"
    - With a valid pass mark only, fewer cases passed than it asks (compared exactly, as fractions): "<passed> of
      <cases> cases pass (<percent>%), below the pass mark of <mark percent>%". An invalid pass mark has its own
      reason above, and is neither compared nor written.
    - Each critical case that fails, in case order, a case listed twice included: "critical case <id> fails:
      <fields, joined with ", ">"
    Outputs are matched to cases by id, the first output for an id counting; an output for no case is ignored.
    `percent` writes the percentages, and the pass mark's percentage is rounded to a whole number. `today` is the day
    of the decision: TODAY, the recorded demonstration's day, unless the caller gives its own.
    """
    reasons: list[str] = []
    if spec.signed_off_by != SIGNER or spec.signed_on is None:
        reasons.append("the specification is not signed off by the contracts lead on a date")
    if spec.signed_on is not None and spec.signed_on < spec.prepared_on:
        reasons.append("the specification is signed before it was prepared")
    if spec.prepared_on > today or (spec.signed_on is not None and spec.signed_on > today):
        reasons.append(f"the specification is dated after today, {today.isoformat()}")
    valid_mark = 0.5 < spec.pass_mark <= 1
    if not valid_mark:
        reasons.append("the pass mark must be above 0.5 and at most 1")
    if not any(case.critical for case in spec.cases):
        reasons.append("the specification has no critical case")
    ids = [case.id for case in spec.cases]
    reasons += [f"the specification lists {cid} twice" for i, cid in enumerate(ids) if cid in ids[:i]]
    if run.customer != spec.customer:
        reasons.append(f"the run is for {run.customer}; the specification is for {spec.customer}")
    if run.spec_version != spec.version:
        reasons.append(f"the run used version {run.spec_version} of the specification; it is version {spec.version}")
    given = [output.case_id for output in run.outputs]
    reasons += [f"the run gives {cid} twice" for i, cid in enumerate(given) if cid in given[:i]]
    by_id: dict[str, Output] = {}
    for output in run.outputs:
        by_id.setdefault(output.case_id, output)
    failures = [(case, failed_fields(case, by_id.get(case.id))) for case in spec.cases]
    passed = sum(not fields for _, fields in failures)
    total = len(spec.cases)
    if valid_mark and (total == 0 or Fraction(passed, total) < Fraction(str(spec.pass_mark))):
        mark = round(spec.pass_mark * 100)
        reasons.append(f"{passed} of {total} cases pass ({percent(passed, total)}%), below the pass mark of {mark}%")
    reasons += [
        f"critical case {case.id} fails: {', '.join(fields)}" for case, fields in failures if case.critical and fields
    ]
    return Gate(passed=not reasons, cases_passed=passed, cases=total, reasons=tuple(reasons))


class Terms(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    reading: Reading
    rate_basis: Literal["per_unit", "per_person"] | None
    occupancy: int | None
    flagged: tuple[str, ...]


def _money(value: object) -> Decimal | None:
    if not isinstance(value, str) or not MONEY.fullmatch(value.strip()):
        return None
    amount = Decimal(value.strip())
    return amount if amount > 0 else None


def _date(value: object) -> date | None:
    if not isinstance(value, str) or not ISO_DATE.fullmatch(value.strip()):
        return None
    try:
        return date.fromisoformat(value.strip())
    except ValueError:
        return None


def _whole(value: object, low: int, high: int) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        return None
    return value


def read_terms(raw: object) -> Terms:
    """Step 4.1's strict reading of a reply. Given: nothing to write."""
    data = raw if isinstance(raw, dict) else {}
    cancellation = None
    given = data.get("cancellation")
    if isinstance(given, dict) and set(given) == {"free_until_days", "charge_percent"}:
        free = _whole(given["free_until_days"], 0, LONGEST_RELEASE)
        charge = _whole(given["charge_percent"], 0, 100)
        if free is not None and charge is not None:
            cancellation = Cancellation(free_until_days=free, charge_percent=charge)
    currency = data.get("currency")
    reading = Reading(
        nightly_rate=_money(data.get("nightly_rate")),
        currency=currency if currency in CURRENCIES else None,
        season_start=_date(data.get("season_start")),
        season_end=_date(data.get("season_end")),
        release_days=_whole(data.get("release_days"), 0, LONGEST_RELEASE),
        cancellation=cancellation,
    )
    basis = data.get("rate_basis")
    return Terms(
        reading=reading,
        rate_basis=basis if basis in ("per_unit", "per_person") else None,
        occupancy=_whole(data.get("occupancy"), 1, 20),
        flagged=tuple(field for field in FIELDS if getattr(reading, field) is None),
    )


class Extraction(BaseModel):
    """One contract's result: the terms, or None with the reason a person must read it, and the calls it took."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    case_id: str
    terms: Terms | None
    for_person: str | None
    calls: int


def recorded_client(*names: str) -> tuple[anthropic.Anthropic, list[httpx2.Request]]:
    """An Anthropic client that sends nothing over the network (step 4.2). Given: nothing to write.

    Each request gets the next of the named replies from recorded.json. It returns the client and the requests it has
    made, so a test can count them and read them. `max_retries=0` turns off the SDK's own retries.
    """
    recorded = json.loads((HERE / "recorded.json").read_text(encoding="utf-8"))
    replies = [recorded[name] for name in names]
    sent: list[httpx2.Request] = []

    def answer(request: httpx2.Request) -> httpx2.Response:
        sent.append(request)
        reply = replies[min(len(sent), len(replies)) - 1]
        return httpx2.Response(reply["status"], headers=reply.get("headers", {}), json=reply["body"])

    client = anthropic.Anthropic(
        api_key="test-key-not-real",
        http_client=httpx2.Client(transport=httpx2.MockTransport(answer)),
        max_retries=0,
    )
    return client, sent


def ask(client: anthropic.Anthropic, text: str) -> Message:
    """The first call: the contract's text, asking for its terms. Given: nothing to write."""
    return client.messages.create(
        model=MODEL, max_tokens=MAX_TOKENS, system=SYSTEM, messages=[{"role": "user", "content": text}]
    )


def ask_again(client: anthropic.Anthropic, text: str, previous: str) -> Message:
    """The one repair: the same request, the reply that was not JSON, and REPAIR. Given: nothing to write."""
    return client.messages.create(
        model=MODEL,
        max_tokens=MAX_TOKENS,
        system=SYSTEM,
        messages=[
            {"role": "user", "content": text},
            {"role": "assistant", "content": previous or "(no text)"},
            {"role": "user", "content": REPAIR},
        ],
    )


def reply_text(message: Message) -> str:
    """Step 4.2: the text blocks of a reply, joined and stripped. Given: nothing to write."""
    return "".join(block.text for block in message.content if block.type == "text").strip()


def extract(client: anthropic.Anthropic, case_id: str, text: str) -> Extraction:
    """Step 4.2's extraction. Given: nothing to write. At most two calls: `ask`, then `ask_again` once.

    For each reply, in this order:
    - stop_reason "refusal": "the model refused"; "max_tokens": "the reply was cut off at the token limit"; anything
      else but "end_turn": "the reply did not finish (<stop reason>)". None of these is repaired.
    - Text (see `reply_text`) that is not a JSON object, with no repair made yet: call `ask_again` with that text.
    - Not a JSON object after the repair: "the reply was not a JSON object, twice".
    - A JSON object: its terms, read by `read_terms`, with for_person None.
    The SDK's errors: an error status (anthropic.APIStatusError): "the model service answered <status code>"; no
    answer (anthropic.APIConnectionError): "the model service could not be reached". The terms are None whenever
    for_person is set, and `calls` counts the calls made.
    """
    calls = 0

    def person(reason: str) -> Extraction:
        return Extraction(case_id=case_id, terms=None, for_person=reason, calls=calls)

    previous: str | None = None
    while True:
        try:
            calls += 1
            message = ask(client, text) if previous is None else ask_again(client, text, previous)
        except anthropic.APIStatusError as error:
            return person(f"the model service answered {error.status_code}")
        except anthropic.APIConnectionError:
            return person("the model service could not be reached")
        if message.stop_reason == "refusal":
            return person("the model refused")
        if message.stop_reason == "max_tokens":
            return person("the reply was cut off at the token limit")
        if message.stop_reason != "end_turn":
            return person(f"the reply did not finish ({message.stop_reason})")
        body = reply_text(message)
        try:
            raw = json.loads(body)
        except json.JSONDecodeError:
            raw = None
        if isinstance(raw, dict):
            return Extraction(case_id=case_id, terms=read_terms(raw), for_person=None, calls=calls)
        if previous is not None:
            return person("the reply was not a JSON object, twice")
        previous = body


def unit_rate(rate: Decimal | None, basis: str | None, occupancy: int | None) -> Decimal | None:
    """Step 4.3: the rate per unit per night, or None when it cannot be known. Given: nothing to write.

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
    """Step 4.3: every rule the terms break, as (field, reason). Given: nothing to write.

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


def run_build(client: anthropic.Anthropic, spec: Spec, build: str) -> Run:
    """The build's run over every case of the specification, in case order, ready for `gate`.

    For each case, `extract` the case's text (with the case's id). Then the output:
    - For a person: every field empty, and every field in FIELDS flagged.
    - Otherwise: the reading with the nightly rate turned into the unit rate (`unit_rate`), and flagged the fields
      step 4.1 flagged together with the fields of every rule broken (`rule_flags`, with the supplier's currencies
      from PAID_IN, or none when the supplier is not listed), each once, in FIELDS order.
    The run is for the specification's customer and version.
    """
    outputs = []
    for case in spec.cases:
        extraction = extract(client, case.id, case.text)
        if extraction.terms is None:
            empty = Reading(
                nightly_rate=None,
                currency=None,
                season_start=None,
                season_end=None,
                release_days=None,
                cancellation=None,
            )
            outputs.append(Output(case_id=case.id, terms=empty, flagged=FIELDS))
            continue
        terms = extraction.terms
        broken = {field for field, _ in rule_flags(terms, PAID_IN.get(case.supplier, ()))}
        flagged = tuple(field for field in FIELDS if field in broken or field in terms.flagged)
        rate = unit_rate(terms.reading.nightly_rate, terms.rate_basis, terms.occupancy)
        outputs.append(
            Output(case_id=case.id, terms=terms.reading.model_copy(update={"nightly_rate": rate}), flagged=flagged)
        )
    return Run(customer=spec.customer, build=build, spec_version=spec.version, outputs=tuple(outputs))


def gate_report(spec: Spec, run: Run, today: date = TODAY) -> dict[str, object]:
    """The gate report for a run: `gate`'s result, with the build, the specification's version and no acceptance yet.

    Keys, in this order: "build", "spec_version", "passed", "cases_passed", "cases", "reasons" (a list),
    "accepted_by" (None).
    """
    result = gate(spec, run, today)
    return {
        "build": run.build,
        "spec_version": spec.version,
        "passed": result.passed,
        "cases_passed": result.cases_passed,
        "cases": result.cases,
        "reasons": list(result.reasons),
        "accepted_by": None,
    }


def accept(report: dict[str, object], role: str) -> dict[str, object]:
    """A copy of the report, accepted by the role. The report passed in is not changed.

    Refused with ValueError, in this order: a role other than ACCEPTOR: "only the contracts lead accepts a build"; a
    report that did not pass: "a blocked build cannot be accepted"; a report accepted already: "the build is accepted
    already".
    """
    if role != ACCEPTOR:
        raise ValueError("only the contracts lead accepts a build")
    if report.get("passed") is not True:
        raise ValueError("a blocked build cannot be accepted")
    if report.get("accepted_by") is not None:
        raise ValueError("the build is accepted already")
    return {**report, "accepted_by": role}


def load_spec(path: Path = HERE / "eval-spec.json") -> Spec:
    """The signed specification of step 3.3. Given: nothing to write."""
    data = json.loads(path.read_text(encoding="utf-8"))
    data.pop("_about", None)
    return Spec.model_validate(data)


if __name__ == "__main__":
    spec = load_spec()
    client, _ = recorded_client(*[case.id for case in spec.cases])
    report = gate_report(spec, run_build(client, spec, "v0.4"))
    print(json.dumps(report, indent=1))
    if report["passed"]:
        print(json.dumps(accept(report, "contracts lead")["accepted_by"]))
