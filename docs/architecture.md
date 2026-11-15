# Architecture

Engineering notes, not legal advice.

## Where the guard sits

```
  LLM / planner
      |  tool call: pay(payee_id, account, amount, rail, invoice_ref, memo)
      v
  harness  ---- attaches provenance: which fields came from the vendor master,
      |         the user, a document, an email, or the model itself
      v
  MoneyGuard.submit(PaymentRequest)
      |-- idempotency (ledger memory, then lease store)
      |-- policy.evaluate(request, ledger, policy, now)   pure function
      |      DENY  -> recorded, never sent
      |      HOLD  -> amount reserved, waits for people or time
      |      ALLOW -> amount reserved, executor called once
      v
  executor (bank API client)          people: approve / reject / callback / reconcile
```

Three design decisions shape everything else.

**The model is not trusted with anything.** The guard assumes the agent can be talked into any action by text it reads. It never asks the agent, or another model, whether a payment looks right. It checks facts it can verify without the agent: does the account match the vendor master, is there an invoice in the ledger, did the bank details change last week, how much has gone to this account in three days.

**Provenance comes from the harness, not the model.** Each field in a request carries a `Source`. A tool-calling harness knows which values it pulled from the vendor master and which ones the model produced from a PDF. If the model is allowed to label its own fields, a prompt injection can tell it to lie, which is why every rule that matters has a second check that does not depend on provenance (see the `lying` agent in the evals: it still loses to `ACCOUNT_MISMATCH`).

**Rules are pure; state changes live in one place.** `policy.evaluate` reads a `State` protocol and returns a `Decision`. It does not mutate anything, so every rule is tested with a hand-built ledger and any decision can be replayed. `MoneyGuard` owns the ledger and is the only code that reserves amounts, opens holds and calls the executor.

## The decision

Each rule appends a `Finding` with a code, a verdict (`allow`, `hold`, `deny`), a message, a citation where there is one, and for holds what releases it: a number of approvals, a callback, or a time. `combine` folds them:

- any `deny` wins;
- otherwise any `hold` makes the payment wait for the largest approval count asked for, a callback if any finding asked for one, and the latest `not_before`;
- `allow` findings are notes (the rail's recourse, a partial payment).

Holding rather than denying is deliberate for anything a person can resolve. Denials are for facts no approval should override: the account in the request is not the one on file, the invoice is already paid, the amount is the invoice amount with a digit slipped, a limit is exceeded.

## Reservations

A held payment's amount counts against every limit while it waits, keyed four ways: principal (`daily_limit`), agent (`velocity_count`), payee and account (`payee_daily_limit`, splitting, duplicates). Without that, an agent can open ten holds that each fit under the daily limit and get all ten approved. `test_parallel_holds_cannot_overrun_the_daily_limit` covers this.

Reservations live in a `WindowIndex`: per key, a sorted list of times with a running prefix sum. A window query is two bisections and a subtraction, about 0.6 µs at 10,000 events against 317 µs for a linear scan (see `benchmarks.md`). Appends in time order are O(1). Out-of-order inserts and removals (a rejected hold) rebuild the prefix sums after the change, O(n) for that key.

## Release

`approve`, `verify_callback` and the clock (`release_due`) each call `try_release`, which re-runs the whole policy with the payment's own reservation excluded. The world moves while a payment waits: the invoice gets paid by cheque, the bank details change again, the daily limit fills. A payment approved on Tuesday for an account that changed on Wednesday is denied on re-check with `ACCOUNT_MISMATCH`, not sent.

Holds expire after `hold_ttl` (seven days by default) and release their reservation.

## Segregation of duties

- The requester (the agent and the principal it acts for) cannot approve.
- The person who entered a bank-detail change can neither approve payments to that payee nor perform the callback that verifies the change.
- Approvers have their own limits.
- One approver counts once.

## Bank-detail changes

A change records the old and new account fingerprints, the time, the channel and who entered it. Until a callback to the phone number on file (one that predates the change) confirms the new account, payments are held. The hold lasts `bank_change_hold` (30 days), and after that it lasts until the new account has received at least one payment, so a "sleeper" change that waits out the window is still caught. Changes that arrive by email, letter or through an agent also need an approval. A callback that does not confirm freezes the payee until a person clears it.

## Idempotency

The ledger remembers every key it turned into a payment, permanently. A repeat with the same payload replays the stored outcome and does not call the executor. The same key with a different payload is a conflict. Under that, `IdempotencyStore` gives in-flight leases with fencing tokens, so in a multi-worker deployment a worker that stalls past its lease cannot record a result over the worker that took over.

Fingerprints are SHA-256 over canonical JSON in the style of RFC 8785 (sorted keys, no insignificant whitespace), with decimals as strings so `10.0` and `10.00` hash the same and floats are refused.

Keys do not catch an agent that mints a new key per retry. That is what `DUPLICATE_INVOICE` (with invoice-number normalization: `INV-00042`, `inv 42` and `Invoice No. 42` match; `202-67` and `2026-7` do not) and `POSSIBLE_DUPLICATE` are for.

## When the executor fails

If the executor raises, nobody knows whether money moved. The payment goes to `unknown`, keeps its reservation, keeps its idempotency key and keeps its claim on the invoice, so neither a retry with the same key nor a retry with a new key can send it again. A person checks with the bank and calls `reconcile(sent=True|False)`.

## What is not here

- Persistence and concurrency control across processes. The ledger is in memory; the `State` protocol is the seam for a database-backed one.
- Sanctions screening, KYC, account validation services, confirmation-of-payee networks. Plug them in as additional rules.
- Cutoff times and settlement-date calculation. `rails.recall_window` takes a settlement date as input.
