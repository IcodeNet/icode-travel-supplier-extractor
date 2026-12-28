"""Edge cases found in review after the code left the course, each with the fix this repository makes.

The tests from the course's build steps are in the other files; these cover inputs the recorded data never holds.
"""

from datetime import date
from decimal import Decimal

from supplier_extractor import age_bands, build, catalogue, rules

# age bands


def recorded_outputs():
    spec = age_bands.load_spec()
    replies = age_bands.recorded(*[case.id for case in spec.cases])
    return spec, [age_bands.read_output(case.id, raw) for case, raw in zip(spec.cases, replies, strict=True)]


def test_an_output_given_twice_blocks_the_run_whatever_its_order():
    spec, outputs = recorded_outputs()
    empty = age_bands.read_output("acme-xs-02", None)
    for run in ([empty, *outputs], [*outputs, empty]):
        ok, _, reasons = age_bands.gate(spec, run)
        assert not ok and "the run gives acme-xs-02 twice" in reasons


# build


def test_the_gate_takes_the_day_of_the_decision():
    spec = build.load_spec()
    later = spec.model_copy(update={"prepared_on": date(2027, 1, 23), "signed_on": date(2027, 1, 23)})
    client, _ = build.recorded_client(*[case.id for case in spec.cases])
    run = build.run_build(client, later, "v0.4")
    assert "the specification is dated after today, 2027-01-22" in build.gate(later, run).reasons
    assert build.gate(later, run, today=date(2027, 2, 1)).passed
    assert build.gate_report(later, run)["passed"] is False
    assert build.gate_report(later, run, today=date(2027, 2, 1))["passed"] is True


def test_a_rate_per_person_with_many_digits_is_multiplied_exactly():
    rate = Decimal("123456789012345678901234567.89")
    exact = Decimal("246913578024691357802469135.78")
    assert rules.unit_rate(rate, "per_person", 2) == exact
    assert build.unit_rate(rate, "per_person", 2) == exact


# catalogue


def test_a_new_approver_alone_is_shown_and_counted_as_a_change():
    rows = catalogue.read_items(catalogue.HERE / "catalogue.json", "rows")
    db = catalogue.open_catalogue(rows)
    first = rows[0]
    other = "contracts lead" if first.approved_by != "contracts lead" else "contracts assistant"
    again = first.model_copy(update={"approved_by": other})
    assert catalogue.diff(db, [again]) == [f"{first.case_id} approved_by: {first.approved_by} -> {other}"]
    assert catalogue.load(db, [again]) == (0, 1, 0)


def test_a_new_approver_is_shown_beside_changed_terms_too():
    rows = catalogue.read_items(catalogue.HERE / "catalogue.json", "rows")
    db = catalogue.open_catalogue(rows)
    first = rows[0]
    other = "contracts lead" if first.approved_by != "contracts lead" else "contracts assistant"
    release = first.row.release_days + 1
    both = first.model_copy(
        update={"approved_by": other, "row": first.row.model_copy(update={"release_days": release})}
    )
    assert catalogue.diff(db, [both]) == [
        f"{first.case_id} release_days: {first.row.release_days} -> {release}",
        f"{first.case_id} approved_by: {first.approved_by} -> {other}",
    ]
    assert catalogue.load(db, [both]) == (0, 1, 0)
    assert catalogue.approvers(db)[first.case_id] == other


def test_a_partys_price_is_added_up_exactly_however_many_digits_it_has():
    band = age_bands.Band(from_age=0, to_age=None, price=Decimal("99999999999999999999999999.99"))
    assert age_bands.party_price((band,), [40, 38]) == Decimal("199999999999999999999999999.98")


def test_a_partys_price_is_exact_when_the_prices_have_different_places():
    # Two digits each, but 32 places apart: a precision from the digits alone gives 1.00E+30, losing the penny.
    big = age_bands.Band(from_age=0, to_age=17, price=Decimal("1E+30"))
    small = age_bands.Band(from_age=18, to_age=None, price=Decimal("0.01"))
    assert age_bands.party_price((big, small), [9, 40]) == Decimal("1000000000000000000000000000000.01")


def test_a_partys_price_keeps_the_carry_of_many_people():
    nines = age_bands.Band(from_age=0, to_age=None, price=Decimal("9" * 30))
    assert age_bands.party_price((nines,), [30] * 12) == Decimal(int("9" * 30) * 12)


def test_a_percentage_is_rounded_half_up_to_a_whole_number():
    assert [build.percent(1, 8), build.percent(1, 3), build.percent(2, 3), build.percent(0, 0)] == [13, 33, 67, 0]
