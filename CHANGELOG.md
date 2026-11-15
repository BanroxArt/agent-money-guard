# Changelog

All notable changes to this project are listed here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses [semantic versioning](https://semver.org/) once it reaches 1.0.

## [Unreleased]

## [0.1.0] - 2026-11-15

First version.

- Visible author attribution, a `CITATION.cff` citation file, and `llms.txt`.

- `MoneyGuard`: wraps a payment executor; submit, hold, approve, reject, callback, release by clock, expiry, reconcile after an executor failure; an `as_tool` adapter for agent frameworks; an audit list of every event.
- `policy.evaluate`: a pure function with 30 finding codes across payee identity, provenance, invoice matching, duplicates, limits, velocity, dual control, splitting, amount drift and rail finality. Every threshold is a `Policy` field.
- Held payments reserve their amounts against every limit; every release re-runs the full policy.
- Bank-detail changes: callback to the number on file, extra approval for risky channels, freeze on a failed callback, hold that survives the window until the new account has been paid once.
- Idempotency: permanent key memory in the ledger, plus a lease store with fencing tokens; canonical JSON fingerprints in the style of RFC 8785.
- Detectors: invoice-number normalization, decimal-shift and adjacent-transposition checks, a median/MAD outlier score, steering-language markers.
- `rails`: finality profile per rail and `recall_window` for ACH reversals and returns on a Federal Reserve banking-day calendar.
- `evals`: a deterministic adversarial suite (five attack families, one honest family, 27 variants) with a scripted agent in careful, naive and lying modes, simulated callback desk and approvers, four configurations and a rule-group ablation.
- `python -m moneyguard` with `check`, `eval` and `recall`.
- Docs: architecture, rails and sources, model risk note on SR 26-2 / OCC Bulletin 2026-13, eval method and results, benchmarks.
