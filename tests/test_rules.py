"""Tests for step 4.3. They read the given extractions and terms made here: no network, no model."""

from datetime import date
from decimal import Decimal

import pytest

from supplier_extractor.rules import Extraction, Reading, Terms, load, review_queue, rule_flags, unit_rate

EXTRACTIONS, CURRENCIES = load()
READING = Reading(
    nightly_rate=Decimal("100.00"),
    currency="GBP",
    season_start=date(2027, 5, 1),
    season_end=date(2027, 9, 30),
    release_days=14,
    cancellation=None,
)


def terms(basis="per_unit", occupancy=None, flagged=("cancellation",), **reading: object) -> Terms:
    return Terms(reading=READING.model_copy(update=reading), rate_basis=basis, occupancy=occupancy, flagged=flagged)


def extraction(cid="acme-ct-90", supplier="Acme Test Hotel, Lindos", **kw: object) -> Extraction:
    return Extraction(case_id=cid, supplier=supplier, terms=terms(**kw), for_person=None)


# unit_rate


@pytest.mark.parametrize(
    ("basis", "occupancy", "rate"),
    [
        ("per_unit", None, "84.00"),
        ("per_unit", 3, "84.00"),
        ("per_person", 2, "168.00"),
        ("per_person", 3, "252.00"),
        ("per_person", None, None),
        (None, 2, None),
    ],
)
def test_the_unit_rate(basis, occupancy, rate):
    assert unit_rate(Decimal("84.00"), basis, occupancy) == (Decimal(rate) if rate else None)


def test_no_rate_has_no_unit_rate():
    assert unit_rate(None, "per_unit", None) is None


# rule_flags


def test_good_terms_break_no_rule():
    assert rule_flags(terms(), ("GBP",)) == []


def test_junk_terms_break_every_rule():
    junk = terms(basis=None, currency="EUR", season_start=date(2027, 9, 30), season_end=date(2027, 5, 1))
    assert rule_flags(junk, ("GBP",)) == [
        ("nightly_rate", "the contract does not say whether the rate is per person or per unit"),
        ("currency", "the supplier is paid in GBP, not EUR"),
        ("season_end", "the season ends before it starts"),
    ]


def test_a_rate_per_person_needs_its_occupancy():
    assert rule_flags(terms(basis="per_person"), ("GBP",)) == [
        ("nightly_rate", "a rate per person with no occupancy stated")
    ]
    assert rule_flags(terms(basis="per_person", occupancy=2), ("GBP",)) == []


def test_a_supplier_paid_in_two_currencies_names_both():
    assert rule_flags(terms(currency="USD"), ("GBP", "EUR")) == [
        ("currency", "the supplier is paid in GBP or EUR, not USD")
    ]


def test_a_season_of_one_day_is_fine_and_of_none_is_not():
    assert rule_flags(terms(season_end=date(2027, 5, 2), release_days=0), ("GBP",)) == []
    assert rule_flags(terms(season_end=date(2027, 5, 1)), ("GBP",)) == [
        ("season_end", "the season ends before it starts")
    ]


@pytest.mark.parametrize(("days", "broken"), [(151, False), (152, True), (200, True)])
def test_a_release_period_shorter_than_the_season(days, broken):
    # 1 May to 30 September 2027 is 152 days.
    flags = rule_flags(terms(release_days=days), ("GBP",))
    assert (flags == [("release_days", "the release period is as long as the season")]) is broken
    assert flags == [] or broken


def test_empty_fields_break_no_rule():
    empty = terms(nightly_rate=None, currency=None, season_start=None, basis=None)
    assert rule_flags(empty, ("GBP",)) == []


# review_queue


def test_the_given_queue():
    queue = review_queue(EXTRACTIONS, CURRENCIES)
    assert [(i.priority, i.case_id, i.checks) for i in queue] == [
        (0, "acme-ct-06", ("read the contract: the reply was cut off at the token limit",)),
        (1, "acme-ct-03", ("release_days: not read from the contract",)),
        (2, "acme-ct-04", ("season_end: the season ends before it starts",)),
        (2, "acme-ct-05", ("currency: the supplier is paid in GBP, not EUR",)),
        (2, "acme-ct-07", ("nightly_rate: a rate per person with no occupancy stated",)),
        (3, "acme-ct-01", ()),
        (3, "acme-ct-02", ()),
    ]


def test_a_rate_per_person_with_its_occupancy_becomes_the_unit_rate():
    item = next(i for i in review_queue(EXTRACTIONS, CURRENCIES) if i.case_id == "acme-ct-02")
    assert item.row is not None and item.row.nightly_rate == Decimal("168.00")


def test_nothing_is_approved_yet():
    assert all(item.approved_by is None for item in review_queue(EXTRACTIONS, CURRENCIES))


def test_checks_follow_the_fields_order_and_a_costly_field_comes_first():
    item = review_queue(
        [extraction(basis="per_person", currency="EUR", flagged=("cancellation",))],
        {"Acme Test Hotel, Lindos": ("GBP",)},
    )[0]
    assert item.checks == (
        "nightly_rate: a rate per person with no occupancy stated",
        "currency: the supplier is paid in GBP, not EUR",
        "cancellation: not read from the contract",
    )
    assert item.priority == 1
    assert item.row is not None and item.row.nightly_rate is None


def test_a_broken_rule_on_a_costly_field_comes_first_too():
    item = review_queue(
        [extraction(flagged=(), cancellation=None, release_days=200)], {"Acme Test Hotel, Lindos": ("GBP",)}
    )[0]
    assert item.checks == ("release_days: the release period is as long as the season",)
    assert item.priority == 1


def test_a_supplier_not_on_the_list_is_paid_in_nothing():
    item = review_queue([extraction(flagged=())], {})[0]
    assert item.checks == ("currency: the supplier is not on the supplier list",)


def test_the_queue_sorts_by_priority_then_case_id():
    given = [
        extraction("acme-ct-92", flagged=()),
        extraction("acme-ct-91", flagged=()),
        extraction("acme-ct-90", flagged=("currency",), currency=None),
    ]
    queue = review_queue(given, {"Acme Test Hotel, Lindos": ("GBP",)})
    assert [(i.priority, i.case_id) for i in queue] == [(2, "acme-ct-90"), (3, "acme-ct-91"), (3, "acme-ct-92")]
