"""Step 4.2: extraction on recorded replies.

Step 4.1 fixes what the extractor hands on. This step puts a model in front of it: one call to the Messages API per
contract, with the contract's text, asking for the terms as a JSON object. The reply is read the way course 2 teaches:
the stop reason first, then the text, with one repair at most, and anything unclear goes to a person with a reason.
No call leaves this computer: `recorded_client` plays the model with the replies in recorded.json, through httpx2's
MockTransport, so there is no network, no key and no charge. Run it with `python -m supplier_extractor.extraction`.
"""

import json
import re
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Literal

import anthropic
import httpx2
from anthropic.types import Message
from pydantic import BaseModel, ConfigDict

HERE = Path(__file__).parent / "data" / "extraction"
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
CONTRACT = (
    "Double room: GBP 142.00 per room per night, room only, 1 May 2027 to 30 September 2027. Release: 14 days before "
    "arrival. Cancellation: free until 21 days before arrival, then 50% of the stay."
)


# Step 4.1's contract, as it is: given.
FIELDS = ("nightly_rate", "currency", "season_start", "season_end", "release_days", "cancellation")
CURRENCIES = ("GBP", "EUR")
MONEY = re.compile(r"[0-9]+(\.[0-9]{1,2})?")
ISO_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
LONGEST_RELEASE = 365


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
    """An Anthropic client that sends nothing over the network, as in course 2. Given: nothing to write.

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
    """The text of every text block of a reply, joined in order, stripped. Other blocks are left out."""
    return "".join(block.text for block in message.content if block.type == "text").strip()


def extract(client: anthropic.Anthropic, case_id: str, text: str) -> Extraction:
    """One contract's terms, or the reason a person must read it. At most two calls: `ask`, then `ask_again` once.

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


if __name__ == "__main__":
    for names in (("harbour",), ("chatty", "repaired"), ("chatty", "chatty_again"), ("cut_off",), ("overloaded",)):
        client, sent = recorded_client(*names)
        result = extract(client, "acme-ct-01", CONTRACT)
        if result.terms is None:
            outcome = f"for a person: {result.for_person}"
        else:
            outcome = f"flagged {', '.join(result.terms.flagged) or 'nothing'}"
        print(f"{' then '.join(names)}: {outcome} ({result.calls} call{'s' * (result.calls != 1)})")
