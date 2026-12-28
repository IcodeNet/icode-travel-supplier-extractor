"""Tests for step 4.2. The model is played by recorded replies through httpx2's MockTransport: no network, no key."""

import json

import anthropic
import httpx2
import pytest

from supplier_extractor.extraction import CONTRACT, HERE, REPAIR, extract, recorded_client, reply_text


def run(*names: str):
    client, sent = recorded_client(*names)
    return extract(client, "acme-ct-01", CONTRACT), sent


# reply_text


def test_the_text_of_every_text_block_is_joined_and_other_blocks_left_out():
    client, _ = recorded_client("harbour")
    message = client.messages.create(model="m", max_tokens=1, messages=[{"role": "user", "content": "x"}])
    first = message.content[0].model_copy(update={"text": ' {"a": '})
    second = message.content[0].model_copy(update={"text": "1} "})
    tool = anthropic.types.ToolUseBlock(id="toolu_acme_01", input={}, name="lookup", type="tool_use")
    joined = message.model_copy(update={"content": [first, tool, second]})
    assert reply_text(joined) == '{"a": 1}'


# extract


def test_a_clean_reply_gives_terms_in_one_call():
    result, sent = run("harbour")
    assert result.for_person is None and result.calls == 1 and len(sent) == 1
    assert result.terms is not None and result.terms.flagged == ()
    assert str(result.terms.reading.nightly_rate) == "142.00"


def test_the_request_carries_the_contract_and_asks_for_json():
    _, sent = run("harbour")
    body = json.loads(sent[0].content)
    assert body["messages"] == [{"role": "user", "content": CONTRACT}]
    assert "JSON object only" in body["system"] and "Never guess" in body["system"]


def test_words_around_the_json_get_one_repair_that_works():
    result, sent = run("chatty", "repaired")
    assert result.for_person is None and result.calls == 2 and len(sent) == 2
    repair = json.loads(sent[1].content)["messages"]
    assert repair[0] == {"role": "user", "content": CONTRACT}
    assert repair[1]["role"] == "assistant" and repair[1]["content"].startswith("Here are the terms")
    assert repair[2] == {"role": "user", "content": REPAIR}


def test_a_second_bad_reply_goes_to_a_person_and_no_third_call_is_made():
    result, sent = run("chatty", "chatty_again", "harbour")
    assert (result.terms, result.for_person, result.calls) == (None, "the reply was not a JSON object, twice", 2)
    assert len(sent) == 2


def test_a_json_list_is_not_an_object():
    result, sent = run("a_list", "repaired")
    assert result.for_person is None and result.calls == 2


@pytest.mark.parametrize(
    ("name", "reason"),
    [("cut_off", "the reply was cut off at the token limit"), ("refusal", "the model refused")],
)
def test_a_reply_that_did_not_finish_goes_to_a_person_without_a_repair(name, reason):
    result, sent = run(name, "harbour")
    assert (result.terms, result.for_person, result.calls, len(sent)) == (None, reason, 1, 1)


@pytest.mark.parametrize(
    ("name", "reason"),
    [("cut_off", "the reply was cut off at the token limit"), ("refusal", "the model refused")],
)
def test_the_stop_reason_of_the_repair_is_read_too(name, reason):
    result, sent = run("chatty", name)
    assert (result.terms, result.for_person, result.calls, len(sent)) == (None, reason, 2, 2)


def test_another_stop_reason_is_named():
    client, _ = recorded_client("harbour")
    recorded = json.loads((HERE / "recorded.json").read_text(encoding="utf-8"))
    body = {**recorded["harbour"]["body"], "stop_reason": "pause_turn"}
    client = anthropic.Anthropic(
        api_key="test-key-not-real",
        http_client=httpx2.Client(transport=httpx2.MockTransport(lambda request: httpx2.Response(200, json=body))),
        max_retries=0,
    )
    result = extract(client, "acme-ct-01", CONTRACT)
    assert (result.terms, result.for_person) == (None, "the reply did not finish (pause_turn)")


def test_an_overloaded_service_goes_to_a_person():
    result, sent = run("overloaded")
    assert (result.terms, result.for_person, result.calls, len(sent)) == (None, "the model service answered 529", 1, 1)


def test_an_unreachable_service_goes_to_a_person():
    def refuse(request):
        raise httpx2.ConnectError("refused", request=request)

    client = anthropic.Anthropic(
        api_key="test-key-not-real", http_client=httpx2.Client(transport=httpx2.MockTransport(refuse)), max_retries=0
    )
    result = extract(client, "acme-ct-01", CONTRACT)
    assert (result.terms, result.for_person, result.calls) == (None, "the model service could not be reached", 1)


def test_an_overload_on_the_repair_is_named_too():
    result, _ = run("chatty", "overloaded")
    assert (result.for_person, result.calls) == ("the model service answered 529", 2)


def test_values_that_do_not_fit_are_flagged_not_sent_to_a_person():
    result, _ = run("day_first")
    assert result.for_person is None and result.terms is not None
    assert result.terms.flagged == ("season_start",)


def test_a_rate_per_person_keeps_its_basis_and_occupancy():
    result, _ = run("per_person")
    assert result.terms is not None
    assert (str(result.terms.reading.nightly_rate), result.terms.rate_basis, result.terms.occupancy) == (
        "84.00",
        "per_person",
        2,
    )


def test_the_case_id_is_kept():
    client, _ = recorded_client("harbour")
    assert extract(client, "acme-ct-77", CONTRACT).case_id == "acme-ct-77"
