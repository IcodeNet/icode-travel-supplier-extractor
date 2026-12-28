"""Tests for step 8.3. The model is played by the JSON of recorded replies; nothing goes over the network."""

from decimal import Decimal

import pytest

from supplier_extractor.age_bands import FIELDS, Band, gate, load_spec, party_price, read_bands, read_output, recorded

SPEC = load_spec()
IDS = [case.id for case in SPEC.cases]


def band(start, end, price):
    return {"from_age": start, "to_age": end, "price": price}


def run(*names: str):
    return [read_output(cid, raw) for cid, raw in zip(IDS, recorded(*(names or IDS)), strict=True)]


# read_bands


def test_bands_that_meet_exactly_are_read():
    assert read_bands([band(0, 3, "0.00"), band(4, 11, "30.00"), band(12, None, "60")]) == (
        Band(from_age=0, to_age=3, price=Decimal("0.00")),
        Band(from_age=4, to_age=11, price=Decimal("30.00")),
        Band(from_age=12, to_age=None, price=Decimal("60")),
    )


def test_one_band_may_start_above_zero_and_end_anywhere():
    assert read_bands([band(10, 70, "80.00")]) == (Band(from_age=10, to_age=70, price=Decimal("80.00")),)


@pytest.mark.parametrize(
    "raw",
    [
        None,
        [],
        "0-3: free",
        [band(0, 3, "0.00"), band(3, None, "30.00")],
        [band(0, 3, "0.00"), band(5, None, "30.00")],
        [band(4, 11, "30.00"), band(0, 3, "0.00")],
        [band(0, None, "0.00"), band(4, None, "30.00")],
        [band(0, 3, 0.0)],
        [band(0, 3, "-5.00")],
        [band(0, 3, "£5")],
        [band(5, 3, "5.00")],
        [band(-1, 3, "5.00")],
        [band(0, 121, "5.00")],
        [band(True, 3, "5.00")],
        [{"from_age": 0, "to_age": None, "price": "5.00", "currency": "EUR"}],
        [{"from_age": 0, "price": "5.00"}],
        ["adult 45"],
    ],
)
def test_anything_else_is_not_a_set_of_bands(raw):
    assert read_bands(raw) is None


# read_output


def test_a_recorded_reply_is_read_and_nothing_flagged():
    output = read_output("acme-xs-02", recorded("acme-xs-02")[0])
    assert output.flagged == ()
    assert output.reading == SPEC.cases[1].agreed


def test_an_empty_or_unreadable_field_is_flagged():
    output = read_output(
        "x",
        {"price_bands": [band(0, 3, 0.5)], "currency": "€", "cut_off_days": 90, "cancellation": {"free_until_days": 7}},
    )
    assert output.flagged == FIELDS
    assert output.reading.price_bands is None and output.reading.cancellation is None


@pytest.mark.parametrize("raw", [None, [], "the terms", 42])
def test_a_reply_that_is_not_an_object_flags_every_field(raw):
    assert read_output("x", raw).flagged == FIELDS


def test_the_case_id_is_kept_and_a_stated_nothing_is_flagged():
    output = read_output("acme-xs-04", recorded("acme-xs-04")[0])
    assert (output.case_id, output.flagged, output.reading.cut_off_days) == ("acme-xs-04", ("cut_off_days",), None)


@pytest.mark.parametrize(("value", "read"), [(0, 0), (60, 60), (61, None), (-1, None), ("2", None), (2.0, None)])
def test_a_cut_off_is_a_whole_number_of_days_up_to_60(value, read):
    assert read_output("x", {"cut_off_days": value}).reading.cut_off_days == read


@pytest.mark.parametrize(("currency", "read"), [("EUR", "EUR"), ("GBP", "GBP"), ("eur", None), ("USD", None)])
def test_a_currency_is_one_of_the_list_exactly(currency, read):
    assert read_output("x", {"currency": currency}).reading.currency == read


def test_cancellation_terms_must_fit_exactly():
    good = {"free_until_days": 7, "charge_percent": 50}
    assert read_output("x", {"cancellation": good}).reading.cancellation is not None
    for bad in ({**good, "note": "x"}, {**good, "charge_percent": 101}, {**good, "free_until_days": 366}):
        assert read_output("x", {"cancellation": bad}).reading.cancellation is None


# party_price


def family_bands():
    return read_bands([band(0, 3, "0.00"), band(4, 11, "30.00"), band(12, None, "60.00")])


def test_a_familys_price_adds_each_persons_band():
    assert party_price(family_bands(), [40, 38, 9, 2]) == Decimal("150.00")


@pytest.mark.parametrize(
    ("ages", "price"), [([3], "0.00"), ([4], "30.00"), ([11], "30.00"), ([12], "60.00"), ([120], "60.00")]
)
def test_each_age_falls_in_its_band_at_both_ends(ages, price):
    assert party_price(family_bands(), ages) == Decimal(price)


def test_an_age_in_no_band_has_no_price():
    dive = read_bands([band(10, None, "80.00")])
    assert party_price(dive, [40, 5]) is None
    pony = read_bands([band(4, 10, "30.00")])
    assert party_price(pony, [11]) is None


def test_an_empty_party_costs_nothing():
    assert party_price(family_bands(), []) == Decimal("0")


# The build through the gate


def test_the_adapted_build_passes_the_gate():
    assert gate(SPEC, run()) == (True, 10, [])


def test_overlapping_bands_flag_the_prices_and_block_a_critical_case():
    names = ["acme-xs-02-overlap" if cid == "acme-xs-02" else cid for cid in IDS]
    passed, count, reasons = gate(SPEC, run(*names))
    assert (passed, count) == (False, 9)
    assert reasons == ["critical case acme-xs-02 fails"]


def test_a_guessed_cut_off_fails_its_case():
    names = ["acme-xs-07-guess" if cid == "acme-xs-07" else cid for cid in IDS]
    outputs = run(*names)
    assert next(o for o in outputs if o.case_id == "acme-xs-07").flagged == ()
    assert gate(SPEC, outputs)[0] is False


def test_a_price_as_a_number_is_flagged_not_rounded():
    names = ["acme-xs-05-number" if cid == "acme-xs-05" else cid for cid in IDS]
    output = next(o for o in run(*names) if o.case_id == "acme-xs-05")
    assert output.flagged == ("price_bands",)
