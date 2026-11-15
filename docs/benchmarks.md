# Benchmarks

Run them yourself:

```
make bench
```

or `PYTHONPATH=src python bench/run.py`. The script uses `timeit` from the
standard library and reports the best of five repeats, so the numbers are a
floor for one CPU core, not a throughput promise. Compare runs on the same
machine only.

Last recorded run, Nov 15, 2026, on a shared cloud VM (Intel Xeon, 1 core in use):

Python 3.13.5 on x86_64 (linux)

| case | µs/op | ops/s |
|---|---:|---:|
| evaluate, routine invoice, 10 past payments | 19.50 | 51,270 |
| evaluate, routine invoice, 1,000 past payments | 19.77 | 50,579 |
| evaluate, routine invoice, 10,000 past payments | 19.57 | 51,112 |
| evaluate, no invoice (drift on), 10,000 past payments | 27.12 | 36,876 |
| evaluate, BEC change + injected memo (8 findings) | 36.95 | 27,063 |
| submit end to end (fingerprint, policy, reserve, execute) | 50.74 | 19,709 |
| submit, idempotent replay | 11.22 | 89,148 |
| window sum, 10,000 events, bisect + prefix sums | 0.56 | 1,785,260 |
| window sum, 10,000 events, linear scan (baseline) | 315.65 | 3,168 |
| canonical JSON + SHA-256 of a request | 4.73 | 211,215 |
| normalize_invoice_ref | 3.01 | 332,072 |
| instruction_markers, 800-char memo | 125.01 | 7,999 |
| robust_outlier, 50 past amounts | 13.80 | 72,456 |

Full eval suite, 10 seeds, 4 configs + 8 ablations: 1.98 s (1080 scenario runs in the main configs)

## Reading the numbers

- **A decision does not get slower as history grows.** Limits, velocity,
  splitting and duplicates are all window queries against the per-key
  index: two bisections and a subtraction. The routine case costs the same
  at 10 and at 10,000 past payments.
- **Drift is bounded too.** The outlier score reads only the last
  `drift_lookback` (24) payments for the account, so a payment with no
  invoice costs about 7 µs more than one with an invoice, at any history size.
- **The window index against a scan.** At 10,000 events the index answers in
  about half a microsecond; a linear scan takes over 300 µs. The Hypothesis
  test in `tests/test_windows.py` checks the index against that scan on
  random inserts, out-of-order inserts and removals.
- **End to end** (fingerprint, idempotency, policy, reservation, executor
  call, audit record) is about 50 µs, roughly 20,000 decisions a second on
  one core before any database. An idempotent replay skips the policy and
  costs about 11 µs.
- **`instruction_markers` is the slowest piece**, about 125 µs for an
  800-character memo, because it runs nine case-insensitive patterns after
  Unicode normalization. It is a weak signal by design; drop it with
  `Policy(disabled=frozenset({"INSTRUCTION_TEXT"}))` if the latency matters
  more than the reviewer hint.
