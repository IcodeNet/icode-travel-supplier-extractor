# Supplier contract and rate extractor

An [iCode.net](https://icode.net) portfolio project for **holiday and travel**.

**The goal:** load the rates, seasons, release periods and cancellation terms in a tour operator's supplier contracts into its catalogue, correctly, without anyone typing them by hand, and send everything doubtful to a person.

**What it does:** a model reads each contract and answers with its terms as JSON. Code then reads that answer strictly: money as exact decimals, dates only in ISO form (`2027-05-01`), every value in range. Anything that does not fit is left empty and flagged. Rules in code catch what no reading can see, such as a season that ends before it starts, or a rate per person with no occupancy. Every proposed row waits in a review queue, riskiest first, for the contracts team to approve. Approved rows go into the catalogue all together or not at all, and the team sees the changes first. On every change, the whole build is scored against a golden set the customer signed, and only the contracts lead can accept a build that passed.

**Why:** a tour operator loses money on contract terms typed by hand: a release period typed twice, a day-first date read the wrong way round, a rate per person loaded as a rate per room. A prototype built straight from "an AI that loads the rates" can score 100% on the request and still get only one contract in six right for the people who use it. This build is judged by what the contracts team needs.

The customer is acme-travel, an invented tour operator that sells holidays on Rhodes. Its suppliers are invented too: every supplier, contract, price, date and reply in this repository is made up.

## The course that builds it

This is the capstone of [course 8, The field engagement capstone](https://github.com/IcodeNet/icode-course-fde-capstone). The extractor is built step by step in [Module 4, the thin build](https://github.com/IcodeNet/icode-course-fde-capstone/blob/main/course/exercises/40/README.md), and adapted for a second customer in [step 8.3, the build, adapted](https://github.com/IcodeNet/icode-course-fde-capstone/blob/main/course/exercises/84/README.md). The code here is the course's reviewed solution, put into one Python package that a business can install and run.

The course also writes the engagement around the build: the discovery brief, the scope of work, the signed evaluation specification, the executive demo, the adoption funnel, the handover pack and the pattern for the next team. Those documents live in the course; this repository carries the extractor on.

## What is in it

One module per build step. Each module stands alone, as its step built it, and reads its recorded data from [`supplier_extractor/data`](supplier_extractor/data).

| Module | Course step | What it does |
|---|---|---|
| [`contract.py`](supplier_extractor/contract.py) | [4.1 The extractor's contract](https://github.com/IcodeNet/icode-course-fde-capstone/blob/main/course/exercises/40/README.md) | Reads a model's reply strictly into contract terms: money only from text into `Decimal`, ISO dates only, whole numbers in range, a currency from the list exactly, the rate basis kept; every empty field flagged |
| [`extraction.py`](supplier_extractor/extraction.py) | [4.2 Extraction on recorded replies](https://github.com/IcodeNet/icode-course-fde-capstone/blob/main/course/exercises/42/README.md) | One call to the Anthropic Messages API per contract. It reads the stop reason first (a refusal, or a reply cut off at the token limit, goes to a person), makes one repair at most, and sends the service's errors to a person with the reason |
| [`rules.py`](supplier_extractor/rules.py) | [4.3 Rules in code, and a person for the rest](https://github.com/IcodeNet/icode-course-fde-capstone/blob/main/course/exercises/44/README.md) | Turns a rate per person into the rate per unit only when the occupancy is stated, applies the rules no reading can see, and builds the review queue, riskiest first |
| [`catalogue.py`](supplier_extractor/catalogue.py) | [4.4 Into the catalogue](https://github.com/IcodeNet/icode-course-fde-capstone/blob/main/course/exercises/46/README.md) | Loads approved rows into a SQLite catalogue all or none, safe to repeat (a second load changes nothing), after a diff that shows each old and new value |
| [`build.py`](supplier_extractor/build.py) | [4.5 The gate on every change](https://github.com/IcodeNet/icode-course-fde-capstone/blob/main/course/exercises/48/README.md) | Runs the whole build over the signed golden set, scores it with the gate, writes the gate report, and lets only the contracts lead accept a build that passed, once |
| [`age_bands.py`](supplier_extractor/age_bands.py) | [8.3 The build, adapted](https://github.com/IcodeNet/icode-course-fde-capstone/blob/main/course/exercises/84/README.md) | The same strict reading adapted for acme-excursions, a second invented customer whose contracts price by age band, with a party's price worked out in code and a short gate run on recorded readings. The short gate scores only: it does not check the sign-off or the pass mark's range, as `build.gate` does |

The gate's rule (from [step 3.3](https://github.com/IcodeNet/icode-course-fde-capstone/blob/main/course/exercises/34/README.md)): a build is blocked by any failing critical case, whatever its average, and by a pass rate below the signed pass mark. A field the contract does not state passes only when it is empty and flagged, so a filled-in default fails. A stated field passes only with its agreed value, unflagged.

## Run it

You need Python 3.12 or later. Nothing calls a model or the network: the model is played by recorded replies through httpx2's `MockTransport` (a fake connection that answers from a file), so there is no key and no charge.

```sh
git clone https://github.com/IcodeNet/icode-travel-supplier-extractor.git
cd icode-travel-supplier-extractor
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -e ".[dev]"

python -m supplier_extractor.rules       # the review queue, riskiest first
python -m supplier_extractor.catalogue   # the diff, then a first and a second load
python -m supplier_extractor.build       # the gate report of the recorded build, version 0.4: 10 of 10, passed, accepted
```

Every module in the table runs the same way: `python -m supplier_extractor.<module>`.

### A real model, free, on your own computer

[Ollama](https://ollama.com/download) answers the Messages API on your own computer ([Ollama's Anthropic compatibility](https://docs.ollama.com/api/anthropic-compatibility)), so the same `extract` works with a client pointed at it. With Ollama running and `ollama pull llama3.2` done:

```sh
python -c '
import anthropic
from supplier_extractor import extraction
extraction.MODEL = "llama3.2"
client = anthropic.Anthropic(base_url="http://127.0.0.1:11434", api_key="ollama", max_retries=0)
print(extraction.extract(client, "acme-ct-01", extraction.CONTRACT))
'
```

The key is a placeholder that Ollama ignores, and nothing leaves your computer. A small local model often wraps its JSON in words or misreads a field: every such outcome is one that `extract` already handles. No test needs this.

## Test it

```sh
ruff check .           # lint
ruff format --check .  # layout
pytest                 # 238 offline tests, on recorded replies
```

The tests come from the build steps of the course, with six more for the changes below, and step 3.3's tests of the gate ([`tests/test_gate.py`](tests/test_gate.py)), added after an independent review. Each course test catches a mistake the course plants on purpose, such as money read from a float, a refusal sent for repair, a row approved by the wrong role loaded, or a blocked build accepted. [CI](.github/workflows/ci.yml) runs the same three commands on Python 3.12 and 3.13, on pushes to main and on pull requests.

## Use it for your own contracts

1. Write the agreed readings of a sample of your own contracts as a golden set, in the shape of [`data/build/eval-spec.json`](supplier_extractor/data/build/eval-spec.json), and have the person who owns the catalogue sign it.
2. Put your own supplier list in `PAID_IN` in `build.py`, with the currencies each supplier is paid in.
3. Record your model's replies, or call a model, and run `build.py`'s `run_build` and `gate_report` on every change. Pass `today=` the day of the decision: without it, the gate uses the recorded demonstration's day, 22 January 2027.
4. Keep the review queue: a person approves every row before it reaches the catalogue.
5. Bind approvals to people. `catalogue.load` trusts the `approved_by` role it is given, and `build.accept` trusts the role name and the report it is given; neither knows who is signed in. In your own system, record each approval and each acceptance where only the signed-in contracts team can write it, tied to the exact rows, build and specification they saw, and keep that record as the evidence. `accept` refuses a second acceptance only of the copy it returned.

Contracts hold commercial terms and sometimes names. Before you send real contracts to a model, agree with the data protection officer where the text goes, as [step 2.2](https://github.com/IcodeNet/icode-course-fde-capstone/blob/main/course/exercises/22/README.md) shows. Never put real contracts in this repository.

## Changes since the course

A review of this repository found edge cases that the recorded data never reaches. This repository fixes them, and [`tests/test_edge_cases.py`](tests/test_edge_cases.py) holds a test for each:

- `age_bands.gate` blocks a run that gives an output twice for a case, so the result never depends on their order.
- `build.gate` and `build.gate_report` take the day of the decision, `today`, instead of always the demonstration's day.
- A rate per person is multiplied exactly, and a party's price added up exactly, however many digits they have (Decimal's default keeps only 28) and however far apart their places are: 1E+30 plus 0.01 is 1000000000000000000000000000000.01, not 1.00E+30.
- A new approver for a catalogue row is shown in the diff, beside any changed terms, and a row whose only change is its approver counts as changed, so a load never writes a change nobody saw. The course's given-diff test gains the line for the new approver of the second recorded contract, acme-ct-02.

## Where it fits

It is project 4 in iCode's holiday and travel portfolio, and the result of the last course of the forward deployed AI engineer track. It is built from the earlier courses' parts:

- [Course 1, Production Python for AI engineers](https://github.com/IcodeNet/icode-course-fde-python): typed Pydantic models and a SQLite store. Its capstone is [icode-hotel-ops-log](https://github.com/IcodeNet/icode-hotel-ops-log).
- [Course 2, Calling frontier models in production](https://github.com/IcodeNet/icode-course-fde-models): `Decimal` money, structured output with one repair at most, and recorded replies. Its capstone is [icode-hotel-guest-assistant](https://github.com/IcodeNet/icode-hotel-guest-assistant).
- [Course 5, Eval gates and production monitoring](https://github.com/IcodeNet/icode-course-fde-evals): golden sets and gates in CI. Its capstone is [icode-logistics-quality-gate](https://github.com/IcodeNet/icode-logistics-quality-gate).

## Licence

Free to use and learn from, not to copy or resell: see [LICENSE](LICENSE). The code uses third-party libraries under their own licences.

## About iCode.net

iCode.net Limited is an AI agency that builds and tests AI systems for businesses, from small firms to councils, law firms and hotels. Registered in England, company number 06249773. To have the iCode.net team build an extractor like this for your business, write to byron@icode.net.
