"""Tests for step 4.1. They read replies made here and the given replies: no network, no model."""

import json
from datetime import date
from decimal import Decimal

import pytest

from supplier_extractor.contract import FIELDS, HERE, Cancellation, read_date, read_money, read_terms

REPLIES = {
    k: v for k, v in json.loads((HERE / "replies.json").read_text(encoding="utf-8")).items() if not k.startswith("_")
}
CLEAN = REPLIES["clean"]


def reply(**changes: object) -> dict[str, object]:
    return {**CLEAN, **changes}


# read_money


@pytest.mark.parametrize(
    ("value", "amount"), [("142", "142"), ("142.00", "142.00"), (" 64.5 ", "64.5"), ("0.01", "0.01")]
)
def test_money_written_as_text_is_read_exactly(value, amount):
    assert read_money(value) == Decimal(amount)


@pytest.mark.parametrize(
    "value", [142.0, 142, "142.005", "£142", "142,00", "-5", "0", "0.00", "", None, True, "1e3", "\u0661\u0664\u0662"]
)
def test_anything_else_is_not_money(value):
    assert read_money(value) is None


# read_date


def test_an_iso_date_is_read():
    assert read_date("2027-06-01") == date(2027, 6, 1)
    assert read_date(" 2027-06-01 ") == date(2027, 6, 1)


@pytest.mark.parametrize("value", ["1/6/27", "01/06/2027", "2027-02-30", "2027-6-1", "June 2027", 20270601, None])
def test_anything_else_is_not_a_date(value):
    assert read_date(value) is None


# read_terms


def test_a_clean_reply_flags_nothing():
    terms = read_terms(CLEAN)
    assert terms.flagged == ()
    assert terms.reading.nightly_rate == Decimal("142.00")
    assert terms.reading.cancellation == Cancellation(free_until_days=21, charge_percent=50)
    assert (terms.rate_basis, terms.occupancy) == ("per_unit", None)


def test_the_given_replies_flag_what_does_not_fit():
    assert {name: read_terms(raw).flagged for name, raw in REPLIES.items()} == {
        "clean": (),
        "rate_as_a_number": ("nightly_rate",),
        "day_first_date": ("season_start",),
        "currency_symbol": ("currency",),
        "nothing_stated": ("release_days",),
        "per_person": (),
    }


def test_a_value_that_does_not_fit_is_flagged_and_left_empty():
    for name, raw in REPLIES.items():
        terms = read_terms(raw)
        assert all(getattr(terms.reading, field) is None for field in terms.flagged), name


@pytest.mark.parametrize("raw", [None, [], "the terms", 42])
def test_a_reply_that_is_not_an_object_flags_every_field(raw):
    terms = read_terms(raw)
    assert terms.flagged == FIELDS
    assert (terms.rate_basis, terms.occupancy) == (None, None)


def test_a_missing_key_is_flagged():
    raw = {k: v for k, v in CLEAN.items() if k != "currency"}
    assert read_terms(raw).flagged == ("currency",)


@pytest.mark.parametrize("currency", ["gbp", "GBP ", "USD", "£"])
def test_a_currency_is_one_of_the_list_exactly(currency):
    assert read_terms(reply(currency=currency)).flagged == ("currency",)


@pytest.mark.parametrize(
    ("days", "flagged"),
    [
        (0, ()),
        (365, ()),
        (366, ("release_days",)),
        (-1, ("release_days",)),
        (True, ("release_days",)),
        (14.0, ("release_days",)),
        ("14", ("release_days",)),
    ],
)
def test_a_release_period_is_a_whole_number_in_range(days, flagged):
    assert read_terms(reply(release_days=days)).flagged == flagged


@pytest.mark.parametrize(
    "cancellation",
    [
        {"free_until_days": 21},
        {"free_until_days": 21, "charge_percent": 50, "note": "x"},
        {"free_until_days": 21, "charge_percent": 101},
        {"free_until_days": -1, "charge_percent": 50},
        {"free_until_days": 366, "charge_percent": 50},
        {"free_until_days": "21", "charge_percent": 50},
        "free until 21 days, then 50%",
    ],
)
def test_cancellation_terms_must_fit_exactly(cancellation):
    assert read_terms(reply(cancellation=cancellation)).flagged == ("cancellation",)


def test_the_cancellation_boundaries_are_allowed():
    terms = read_terms(reply(cancellation={"free_until_days": 365, "charge_percent": 100}))
    assert terms.flagged == ()
    assert read_terms(reply(cancellation={"free_until_days": 0, "charge_percent": 0})).flagged == ()


@pytest.mark.parametrize(
    ("basis", "occupancy", "read"),
    [
        ("per_person", 2, ("per_person", 2)),
        ("per room", 2, (None, 2)),
        ("per_unit", 0, ("per_unit", None)),
        ("per_unit", 21, ("per_unit", None)),
        ("per_unit", 20, ("per_unit", 20)),
        ("per_unit", True, ("per_unit", None)),
    ],
)
def test_the_rate_basis_and_occupancy_are_read_strictly(basis, occupancy, read):
    terms = read_terms(reply(rate_basis=basis, occupancy=occupancy))
    assert (terms.rate_basis, terms.occupancy) == read


def test_flags_follow_the_catalogues_order():
    raw = reply(cancellation=None, nightly_rate=None, season_end="31/10/27")
    assert read_terms(raw).flagged == ("nightly_rate", "season_end", "cancellation")


def test_keys_the_reading_does_not_use_are_ignored():
    assert read_terms(reply(supplier="Acme Harbour Hotel", confidence=0.9)).flagged == ()
