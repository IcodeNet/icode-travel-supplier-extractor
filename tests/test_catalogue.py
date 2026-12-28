"""Tests for step 4.4. They load rows into a catalogue in memory (SQLite): no network, no files written."""

import sqlite3
from datetime import date
from decimal import Decimal

import pytest

from supplier_extractor.catalogue import (
    HERE,
    Cancellation,
    Item,
    Reading,
    diff,
    load,
    not_ready,
    open_catalogue,
    read_items,
    stored,
)

CATALOGUE = read_items(HERE / "catalogue.json", "rows")
APPROVED = read_items(HERE / "approved.json", "items")
ROW = Reading(
    nightly_rate=Decimal("120.00"),
    currency="GBP",
    season_start=date(2027, 5, 1),
    season_end=date(2027, 9, 30),
    release_days=14,
    cancellation=Cancellation(free_until_days=21, charge_percent=50),
)


def item(cid="acme-ct-90", approved_by="contracts assistant", **row: object) -> Item:
    return Item(case_id=cid, row=ROW.model_copy(update=row), approved_by=approved_by)


# not_ready


def test_the_approved_items_are_ready():
    assert not_ready(APPROVED) == []


def test_junk_items_are_not_ready():
    junk = [item(approved_by=None, currency=None), item(approved_by="sponsor", release_days=None, cancellation=None)]
    assert not_ready(junk) == [
        "acme-ct-90: not approved",
        "acme-ct-90: currency is empty",
        "acme-ct-90: given twice",
        "acme-ct-90: approved by the sponsor, who may not approve catalogue rows",
        "acme-ct-90: release_days is empty",
        "acme-ct-90: cancellation is empty",
    ]


@pytest.mark.parametrize("role", ["contracts assistant", "contracts lead"])
def test_the_contracts_team_may_approve(role):
    assert not_ready([item(approved_by=role)]) == []


# diff


def test_the_given_diff():
    assert diff(open_catalogue(CATALOGUE), APPROVED) == [
        "acme-ct-01 nightly_rate: 138.00 -> 142.00",
        "acme-ct-02 nightly_rate: 84.00 -> 168.00",
        # Not in the course's test: the diff also shows a new approver (see README, "Changes since the course").
        "acme-ct-02 approved_by: contracts assistant -> contracts lead",
        "acme-ct-03: new",
    ]


def test_every_changed_field_is_listed_in_order():
    db = open_catalogue([item()])
    new = item(
        release_days=10, nightly_rate=Decimal("99.50"), cancellation=Cancellation(free_until_days=7, charge_percent=100)
    )
    assert diff(db, [new]) == [
        "acme-ct-90 nightly_rate: 120.00 -> 99.50",
        "acme-ct-90 release_days: 14 -> 10",
        "acme-ct-90 cancellation: free until 21 days, then 50% -> free until 7 days, then 100%",
    ]


def test_the_same_amount_written_differently_is_no_change():
    db = open_catalogue([item()])
    assert diff(db, [item(nightly_rate=Decimal("120"))]) == []


def everything(db):
    """Every column of every row, approved_by included."""
    return db.execute("SELECT * FROM catalogue ORDER BY case_id").fetchall()


def test_diff_changes_nothing():
    db = open_catalogue(CATALOGUE)
    before = everything(db)
    diff(db, APPROVED)
    assert set(stored(db)) == {"acme-ct-01", "acme-ct-02", "acme-ct-04"}
    assert everything(db) == before


# load


def test_the_given_load_adds_one_changes_two_and_keeps_one():
    db = open_catalogue(CATALOGUE)
    assert load(db, APPROVED) == (1, 2, 1)
    assert stored(db)["acme-ct-02"].nightly_rate == Decimal("168.00")
    assert set(stored(db)) == {"acme-ct-01", "acme-ct-02", "acme-ct-03", "acme-ct-04"}


def test_loading_the_same_rows_twice_changes_nothing():
    db = open_catalogue(CATALOGUE)
    load(db, APPROVED)
    before = stored(db)
    assert load(db, APPROVED) == (0, 0, 4)
    assert stored(db) == before


def test_a_load_with_one_bad_row_writes_nothing():
    db = open_catalogue(CATALOGUE)
    with pytest.raises(ValueError) as refused:
        load(db, [*APPROVED, item(approved_by=None)])
    assert str(refused.value) == "acme-ct-90: not approved"
    assert stored(db) == stored(open_catalogue(CATALOGUE))


def test_every_problem_is_in_the_message():
    with pytest.raises(ValueError) as refused:
        load(open_catalogue(), [item(approved_by=None, currency=None)])
    assert str(refused.value) == "acme-ct-90: not approved; acme-ct-90: currency is empty"


def test_money_is_stored_exactly():
    db = open_catalogue()
    load(db, [item(nightly_rate=Decimal("0.10")), item("acme-ct-91", nightly_rate=Decimal("199.99"))])
    assert [r.nightly_rate for r in stored(db).values()] == [Decimal("0.10"), Decimal("199.99")]


def test_an_empty_load_does_nothing():
    assert load(open_catalogue(), []) == (0, 0, 0)


@pytest.mark.parametrize("blank", ["", "   "])
def test_blank_text_is_empty(blank):
    assert not_ready([item(currency=blank)]) == ["acme-ct-90: currency is empty"]


def test_zero_is_a_value_not_an_empty_field():
    assert not_ready([item(release_days=0)]) == []


def test_a_missing_rate_is_stored_as_null_and_refused_by_the_schema():
    with pytest.raises(sqlite3.IntegrityError):
        open_catalogue([item(nightly_rate=None)])
