"""Tests for step 4.5. The build runs over the signed specification, with the model played by recorded replies."""

from decimal import Decimal

import pytest

from supplier_extractor.build import FIELDS, PAID_IN, accept, gate, gate_report, load_spec, recorded_client, run_build

SPEC = load_spec()
IDS = [case.id for case in SPEC.cases]


def build(*names: str, label: str = "v0.4"):
    client, sent = recorded_client(*(names or IDS))
    return run_build(client, SPEC, label), sent


# run_build


def test_the_build_makes_one_call_per_case_and_one_output_each():
    run, sent = build()
    assert len(sent) == len(SPEC.cases)
    assert [o.case_id for o in run.outputs] == IDS
    assert (run.customer, run.build, run.spec_version) == ("acme-travel", "v0.4", 2)


def test_build_v0_4_passes_every_case():
    run, _ = build()
    assert gate(SPEC, run).cases_passed == 10


def test_a_rate_per_person_becomes_the_unit_rate():
    run, _ = build()
    case = next(c for c in SPEC.cases if "per_person" in c.traps)
    output = next(o for o in run.outputs if o.case_id == case.id)
    assert output.terms.nightly_rate == case.agreed.nightly_rate


def test_a_field_the_contract_does_not_state_is_empty_and_flagged():
    run, _ = build()
    output = next(o for o in run.outputs if o.case_id == "acme-gs-07")
    assert output.terms.release_days is None and output.flagged == ("release_days",)


def test_a_guessed_release_period_is_carried_into_the_run():
    names = ["acme-gs-07-guess" if cid == "acme-gs-07" else cid for cid in IDS]
    run, _ = build(*names)
    output = next(o for o in run.outputs if o.case_id == "acme-gs-07")
    assert (output.terms.release_days, output.flagged) == (7, ())


def test_a_case_for_a_person_is_empty_and_flagged_in_full():
    run, _ = build(*["overloaded"] * len(IDS))
    assert [o.case_id for o in run.outputs] == IDS
    assert all(o.flagged == FIELDS and o.terms.nightly_rate is None for o in run.outputs)


def test_a_broken_rule_flags_its_field():
    # acme-gs-01's supplier is paid in pounds only; this reply prices it in euros.
    run, _ = build("acme-gs-01-euros", *IDS[1:])
    assert run.outputs[0].flagged == ("currency",)
    assert gate(SPEC, run).cases_passed == 9


def test_the_unit_rate_is_worked_out_from_the_occupancy():
    run, _ = build("acme-gs-01-three-sharing", *IDS[1:])
    assert run.outputs[0].terms.nightly_rate == Decimal("120.00")


def test_the_supplier_list_agrees_with_the_signed_golden_set():
    assert all(case.agreed.currency in PAID_IN[case.supplier] for case in SPEC.cases if case.agreed.currency)


def test_a_supplier_not_on_the_list_flags_the_currency():
    supplier = SPEC.cases[0].supplier
    saved = PAID_IN.pop(supplier)
    try:
        run, _ = build()
    finally:
        PAID_IN[supplier] = saved
    theirs = [o for o, c in zip(run.outputs, SPEC.cases, strict=True) if c.supplier == supplier]
    assert theirs and all("currency" in o.flagged for o in theirs)


# gate_report


def test_the_report_for_build_v0_4():
    run, _ = build()
    assert gate_report(SPEC, run) == {
        "build": "v0.4",
        "spec_version": 2,
        "passed": True,
        "cases_passed": 10,
        "cases": 10,
        "reasons": [],
        "accepted_by": None,
    }


def test_the_report_keeps_the_keys_in_order():
    run, _ = build()
    assert list(gate_report(SPEC, run)) == [
        "build",
        "spec_version",
        "passed",
        "cases_passed",
        "cases",
        "reasons",
        "accepted_by",
    ]


def test_a_guessed_release_period_blocks_the_build():
    names = ["acme-gs-07-guess" if cid == "acme-gs-07" else cid for cid in IDS]
    run, _ = build(*names, label="v0.3")
    report = gate_report(SPEC, run)
    assert (report["passed"], report["cases_passed"], report["reasons"]) == (
        False,
        9,
        ["critical case acme-gs-07 fails: release_days"],
    )


# accept


def passed_report():
    run, _ = build()
    return gate_report(SPEC, run)


def test_the_contracts_lead_accepts_a_passed_build():
    report = passed_report()
    accepted = accept(report, "contracts lead")
    assert accepted["accepted_by"] == "contracts lead"
    assert report["accepted_by"] is None


@pytest.mark.parametrize("role", ["sponsor", "IT lead", "engineer", ""])
def test_nobody_else_accepts_a_build(role):
    with pytest.raises(ValueError, match="^only the contracts lead accepts a build$"):
        accept(passed_report(), role)


def test_a_blocked_build_cannot_be_accepted():
    with pytest.raises(ValueError, match="^a blocked build cannot be accepted$"):
        accept({**passed_report(), "passed": False}, "contracts lead")


def test_a_report_with_passed_as_text_is_not_a_pass():
    with pytest.raises(ValueError, match="^a blocked build cannot be accepted$"):
        accept({**passed_report(), "passed": "true"}, "contracts lead")


def test_a_build_is_accepted_once():
    accepted = accept(passed_report(), "contracts lead")
    with pytest.raises(ValueError, match="^the build is accepted already$"):
        accept(accepted, "contracts lead")


def test_the_role_is_checked_before_the_result():
    with pytest.raises(ValueError, match="only the contracts lead"):
        accept({**passed_report(), "passed": False}, "sponsor")
