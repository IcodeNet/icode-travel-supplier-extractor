"""Tests of step 3.3's gate, from the course, run on build.gate: the same gate the build is scored by.

They score step 3.3's recorded run of build v0.3 and runs made here against the signed specification: no network.
Step 3.3's report() is not part of this package, so its three tests are left out.
"""

import json
from datetime import date
from pathlib import Path

import pytest

from supplier_extractor.build import Gate, Output, Run, failed_fields, gate, load_spec

RUN_FILE = Path(__file__).resolve().parent.parent / "supplier_extractor" / "data" / "gate" / "outputs.json"


def load_run() -> Run:
    """Step 3.3's recorded run of build v0.3."""
    data = json.loads(RUN_FILE.read_text(encoding="utf-8"))
    data.pop("_about", None)
    return Run.model_validate(data)


SPEC = load_spec()
RUN = load_run()


def perfect() -> list[Output]:
    """An output for every case that reads it exactly as agreed."""
    return [
        Output(case_id=c.id, terms=c.agreed, flagged=tuple(f for f, v in c.agreed.model_dump().items() if v is None))
        for c in SPEC.cases
    ]


def run(outputs: list[Output] | None = None, version: int = 2, customer: str = "acme-travel") -> Run:
    return Run(
        customer=customer,
        build="v0.9",
        spec_version=version,
        outputs=tuple(perfect() if outputs is None else outputs),
    )


def wrong(output: Output, **changes: object) -> Output:
    return output.model_copy(update={"terms": output.terms.model_copy(update=changes)})


CASES = {c.id: c for c in SPEC.cases}


# failed_fields


def test_a_perfect_output_fails_no_field():
    assert all(failed_fields(CASES[o.case_id], o) == [] for o in perfect())


def test_a_missing_output_fails_as_no_output():
    assert failed_fields(SPEC.cases[0], None) == ["no output"]


def test_wrong_fields_are_named_in_field_order():
    out = wrong(perfect()[0], currency="USD", nightly_rate=None)
    assert failed_fields(SPEC.cases[0], out) == ["nightly_rate", "currency"]


def test_a_field_the_contract_does_not_state_left_empty_but_not_flagged_fails():
    case = CASES["acme-gs-07"]
    out = next(o for o in perfect() if o.case_id == "acme-gs-07").model_copy(update={"flagged": ()})
    assert failed_fields(case, out) == ["release_days"]


def test_a_guess_for_a_field_the_contract_does_not_state_fails():
    # acme-gs-07 has no release period: the agreed reading is empty, and a guess of 7 days fails.
    case = CASES["acme-gs-07"]
    out = next(o for o in RUN.outputs if o.case_id == "acme-gs-07")
    assert failed_fields(case, out) == ["release_days"]


def test_a_right_value_that_is_flagged_fails():
    out = perfect()[0].model_copy(update={"flagged": ("currency",)})
    assert failed_fields(SPEC.cases[0], out) == ["currency"]


# gate


def test_the_given_run_is_blocked_by_one_critical_case_at_ninety_percent():
    result = gate(SPEC, RUN)
    assert result == Gate(
        passed=False, cases_passed=9, cases=10, reasons=("critical case acme-gs-07 fails: release_days",)
    )


def test_a_perfect_run_passes():
    assert gate(SPEC, run()) == Gate(passed=True, cases_passed=10, cases=10, reasons=())


def test_a_junk_run_fails_every_rule():
    unsigned = SPEC.model_copy(update={"signed_off_by": None})
    result = gate(unsigned, run(outputs=[], version=1))
    assert result.reasons == (
        "the specification is not signed off by the contracts lead on a date",
        "the run used version 1 of the specification; it is version 2",
        "0 of 10 cases pass (0%), below the pass mark of 90%",
        "critical case acme-gs-07 fails: no output",
        "critical case acme-gs-09 fails: no output",
        "critical case acme-gs-10 fails: no output",
    )
    assert result.passed is False


def test_one_non_critical_failure_at_the_pass_mark_passes():
    outputs = perfect()
    outputs[0] = wrong(outputs[0], currency="USD")
    assert gate(SPEC, run(outputs)) == Gate(passed=True, cases_passed=9, cases=10, reasons=())


def test_two_failures_fall_below_the_pass_mark():
    outputs = perfect()
    outputs[0] = wrong(outputs[0], currency="USD")
    outputs[1] = wrong(outputs[1], currency="USD")
    assert gate(SPEC, run(outputs)).reasons == ("8 of 10 cases pass (80%), below the pass mark of 90%",)


def test_a_score_exactly_at_the_pass_mark_passes():
    # 7 of 10 meets a pass mark of 0.7: at the mark is enough.
    spec = SPEC.model_copy(update={"pass_mark": 0.7})
    outputs = perfect()
    for i in (0, 1, 5):
        outputs[i] = wrong(outputs[i], currency="USD")
    assert gate(spec, run(outputs)).passed is True


def test_an_output_for_no_case_is_ignored():
    extra = perfect()[0].model_copy(update={"case_id": "acme-gs-99"})
    assert gate(SPEC, run([*perfect(), extra])).passed is True


def test_a_specification_with_no_cases_never_passes():
    assert gate(SPEC.model_copy(update={"cases": ()}), run([])).reasons == (
        "the specification has no critical case",
        "0 of 0 cases pass (0%), below the pass mark of 90%",
    )


@pytest.mark.parametrize(
    "changes",
    [{"signed_off_by": "sponsor"}, {"signed_off_by": "engineer"}, {"signed_off_by": ""}, {"signed_on": None}],
)
def test_a_perfect_run_against_a_badly_signed_specification_is_blocked(changes):
    result = gate(SPEC.model_copy(update=changes), run())
    assert result.passed is False
    assert result.reasons == ("the specification is not signed off by the contracts lead on a date",)


@pytest.mark.parametrize("mark", [0.0, 0.5, 1.01])
def test_a_pass_mark_out_of_range_blocks_even_a_perfect_run(mark):
    result = gate(SPEC.model_copy(update={"pass_mark": mark}), run())
    assert result.passed is False
    assert result.reasons[0] == "the pass mark must be above 0.5 and at most 1"


def test_a_specification_with_no_critical_case_blocks():
    cases = tuple(c.model_copy(update={"critical": False}) for c in SPEC.cases)
    assert gate(SPEC.model_copy(update={"cases": cases}), run()).reasons == ("the specification has no critical case",)


def test_a_case_listed_twice_in_the_specification_blocks():
    spec = SPEC.model_copy(update={"cases": (*SPEC.cases, SPEC.cases[0])})
    assert gate(spec, run()).reasons == ("the specification lists acme-gs-01 twice",)


def test_a_duplicate_case_cannot_hide_a_critical_failure():
    critical = next(c for c in SPEC.cases if c.id == "acme-gs-07")
    easy = critical.model_copy(
        update={"critical": False, "agreed": critical.agreed.model_copy(update={"release_days": 7}), "traps": ()}
    )
    spec = SPEC.model_copy(update={"cases": (*SPEC.cases, easy)})
    outputs = [o for o in RUN.outputs]
    result = gate(spec, run(outputs))
    assert "the specification lists acme-gs-07 twice" in result.reasons
    assert "critical case acme-gs-07 fails: release_days" in result.reasons


@pytest.mark.parametrize("mark", [float("inf"), 1e308, float("nan")])
def test_a_pass_mark_that_is_not_a_number_to_compare_is_refused_not_raised(mark):
    result = gate(SPEC.model_copy(update={"pass_mark": mark}), run(version=1))
    assert result.passed is False
    assert result.reasons == (
        "the pass mark must be above 0.5 and at most 1",
        "the run used version 1 of the specification; it is version 2",
    )


def test_a_specification_prepared_and_signed_today_passes():
    assert gate(
        SPEC.model_copy(update={"prepared_on": date(2027, 1, 22), "signed_on": date(2027, 1, 22)}), run()
    ).passed


def test_a_specification_signed_before_it_was_prepared_blocks():
    spec = SPEC.model_copy(update={"signed_on": date(2027, 1, 18)})
    assert gate(spec, run()).reasons == ("the specification is signed before it was prepared",)


@pytest.mark.parametrize(
    "changes", [{"signed_on": date(2027, 2, 1)}, {"prepared_on": date(2027, 1, 23), "signed_on": date(2027, 1, 23)}]
)
def test_a_specification_dated_after_today_blocks(changes):
    assert gate(SPEC.model_copy(update=changes), run()).reasons == (
        "the specification is dated after today, 2027-01-22",
    )


def test_the_share_and_the_pass_mark_are_compared_as_exact_fractions():
    # 5 of 6 is 0.8333333333333334 as a float, the same float as this pass mark, so a float comparison would pass;
    # as fractions 5/6 is below 0.8333333333333334, and the gate blocks.
    six = tuple(c for c in SPEC.cases if c.critical) + tuple(c for c in SPEC.cases if not c.critical)[:3]
    spec = SPEC.model_copy(update={"cases": six, "pass_mark": 0.8333333333333334})
    outputs = [o for o in perfect() if o.case_id in {c.id for c in six}]
    i = next(n for n, o in enumerate(outputs) if not CASES[o.case_id].critical)
    outputs[i] = wrong(outputs[i], currency="USD")
    assert gate(spec, run(outputs)).reasons == ("5 of 6 cases pass (83%), below the pass mark of 83%",)


def test_a_run_for_another_customer_blocks():
    assert gate(SPEC, run(customer="acme-excursions")).reasons == (
        "the run is for acme-excursions; the specification is for acme-travel",
    )


def test_an_output_given_twice_blocks_and_the_first_counts():
    outputs = perfect()
    first = next(o for o in outputs if o.case_id == "acme-gs-07")
    second = wrong(first, currency="USD")
    # The first output for acme-gs-07 is right; if the second counted, the critical case would fail too.
    assert gate(SPEC, run([*outputs, second])).reasons == ("the run gives acme-gs-07 twice",)


def test_a_pass_mark_of_one_is_allowed():
    assert gate(SPEC.model_copy(update={"pass_mark": 1.0}), run()).passed is True


def test_a_missing_output_for_a_critical_case_is_named():
    outputs = [o for o in perfect() if o.case_id != "acme-gs-07"]
    assert gate(SPEC, run(outputs)).reasons == ("critical case acme-gs-07 fails: no output",)


def test_every_failed_field_of_a_critical_case_is_named():
    outputs = perfect()
    i = next(n for n, o in enumerate(outputs) if o.case_id == "acme-gs-07")
    outputs[i] = wrong(outputs[i], currency="USD", season_end=None)
    assert gate(SPEC, run(outputs)).reasons == ("critical case acme-gs-07 fails: currency, season_end",)


def test_the_pass_mark_is_written_as_a_whole_percentage():
    # 0.57 * 100 is 56.99999999999999 as a float: cutting it off would print 56%.
    spec = SPEC.model_copy(update={"pass_mark": 0.57})
    outputs = perfect()
    for i in (0, 1, 5, 6, 7):
        outputs[i] = wrong(outputs[i], currency="USD")
    assert gate(spec, run(outputs)).reasons == ("5 of 10 cases pass (50%), below the pass mark of 57%",)


@pytest.mark.parametrize("version", [1.5, "2"])
def test_a_run_version_that_is_not_a_whole_number_is_refused(version):
    with pytest.raises(ValueError):
        Run(customer="acme-travel", build="v0.9", spec_version=version, outputs=())


# report
