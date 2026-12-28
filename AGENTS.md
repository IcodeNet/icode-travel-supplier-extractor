# AGENTS.md

The acme-travel supplier contract and rate extractor (Python, pydantic, the Anthropic SDK), carried on from course 8,
[icode-course-fde-capstone](https://github.com/IcodeNet/icode-course-fde-capstone). Read README.md for what it does.

## Commands

```bash
pip install -e ".[dev]"            # install
ruff check .                       # lint
ruff format --check .              # layout
pytest                             # offline tests, recorded replies only
python -m supplier_extractor.<module>  # run one part, e.g. supplier_extractor.build
```

## Rules

- One module per build step, each standing alone as its step built it. README.md's "Changes since the course"
  lists every way the code differs from the course's solution, each with a test in `tests/test_edge_cases.py`. A fix
  that also applies to the course's solution goes to the course too, so the two stay in step.
- A model's reply is data from outside: read it strictly, and leave empty and flag what does not fit. Never fill
  a default.
- Rules about rates, seasons, currencies and release periods live in plain code in `rules.py` and `build.py`, never
  in the prompt.
- A person approves every row before it reaches the catalogue; the load is all or none, and safe to repeat.
- Only the contracts lead accepts a build, and only one the gate passed.
- Invented data only. acme-travel, acme-excursions and every `Acme` supplier, contract, price and reply are made
  up. No real person's or business's data, and no real contract, anywhere.
- Tests and CI run offline on the recorded replies in `supplier_extractor/data`; never call a model or the network
  in a test.
- Pin dependencies to the versions course 8 pins.
- Every change updates the README where it changes what a reader sees.
- British English, present tense, plain words; explain any technical term.
- Keep it small and readable. Licence: free to use, not to copy or resell (see LICENSE).
