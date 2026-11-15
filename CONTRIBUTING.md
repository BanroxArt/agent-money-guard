# Contributing

Bug reports, new eval scenarios and patches are welcome. For a new rule or a new rail, open an issue first so we can agree on the shape before you write it.

## Setup

```sh
python -m venv .venv && . .venv/bin/activate
python -m pip install -e '.[dev]'
make check
```

`make check` runs ruff (lint and format), the content lint in `scripts/check.py`, mypy in strict mode over `src/`, and pytest including the Hypothesis property tests. CI runs the same steps on Python 3.11 to 3.13.

## Adding or changing a rule

- Rules live in `policy.py` and must stay pure: read the `State` protocol, return findings, mutate nothing.
- Every rule gets a finding code, a unit test that triggers it and one that does not, and a row in the README table.
- If the rule closes an attack, add or extend a scenario family in `evals/scenarios.py` so the eval shows the change. Commit the new numbers in `docs/evals.md` in the same change.
- If a rule rests on an outside source (a regulation, an operating rule, an advisory), cite the public page in the code and in `docs/rails.md`. Do not quote or paraphrase material that is only available under a member license.

## The property tests

`tests/test_properties.py` drives the guard with random sequences of calls and checks invariants (one bank call per key, money only to the account on file, no payment past an invoice, limits hold). Do not weaken an invariant to make a change pass. If an invariant is wrong, say why in the pull request.

## Things we will not merge

- Real account numbers, real routing numbers of real accounts, real names or captured invoices, even redacted. Use the synthetic generators.
- Any call to a model or a network service from the core package or the eval suite.
- Wording that presents the package as legal advice or as certifying anyone's compliance.
- Runtime dependencies in the core package.

## Commit messages

Short imperative subject in lower case (`policy: hold first wire to a changed account`), a blank line, then why. Sign-off is not required.

## Conduct

Everyone taking part in issues, pull requests and reviews is expected to follow the [Code of Conduct](CODE_OF_CONDUCT.md) (Contributor Covenant 2.1). Reports go to opensource@banrox.com and are read by the maintainers only.
