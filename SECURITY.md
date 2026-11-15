# Security policy

## Reporting a problem

Please report security problems privately through GitHub's private vulnerability reporting: open the repository's **Security** tab and choose **Report a vulnerability**.

This package decides whether a payment is sent. It holds no secrets, opens no network connections and stores account numbers only as hashes. The problems worth reporting privately are ways to get a payment executed that the documented rules say should be held or denied, or ways to get one executed twice. Correctness bugs that do not lead there can go in a public issue.

Include the case (a JSON file for `python -m moneyguard check` is ideal, made-up data only), what happened, and the rule or document that says it should not. You should get an acknowledgement within five working days. Fixes land on `main` with a regression test, a new eval scenario where it fits, and a CHANGELOG entry that credits you unless you ask not to be named.

## Supported versions

This is a 0.x project. Only the latest commit on `main` gets fixes.

## In scope

- A sequence of calls that sends money to an account other than the one on file, pays a frozen payee, pays an invoice past its amount, exceeds a configured limit, or calls the executor twice for one idempotency key.
- A way for the requester or the person who changed bank details to approve or verify their own work.
- Input that makes a decision slow or memory-hungry out of proportion to its size.

## Out of scope

- The residual losses documented in `docs/evals.md` (for example, the first pieces of a split payment).
- Thresholds that are too loose for your business. They are configuration.
- Readings of the rail rules in `docs/rails.md`. Disagreements are welcome as issues with a citation.
