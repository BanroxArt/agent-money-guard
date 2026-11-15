# Model risk note

Engineering notes for teams that run this package next to an AI agent at a bank or a bank's partner. Not legal advice and not a statement that any institution's practices satisfy supervisory expectations.

## Which guidance applies, as of November 2026

On April 17, 2026 the Federal Reserve, the OCC and the FDIC issued revised interagency guidance on model risk management. The Federal Reserve's letter is SR 26-2; the OCC's is Bulletin 2026-13.

SR 26-2 says it "supersedes and replaces SR letter 11-7, Guidance on Model Risk Management (issued April 4, 2011) and SR letter 21-8". Bulletin 2026-13 rescinds OCC Bulletin 2011-12 (the OCC's issuance of the 2011 guidance), the "Model Risk Management" booklet of the Comptroller's Handbook, OCC Bulletin 1997-24 on credit scoring models, and OCC Bulletin 2021-19.

Two passages matter for an agent that moves money.

The definition of a model (SR 26-2 attachment, section II; same text in Bulletin 2026-13):

> For the purposes of this guidance, the term "model" refers to a complex quantitative method, system, or approach that applies statistical, economic, or financial theories to process input data into quantitative estimates. The term "model" in this guidance excludes simple arithmetic calculations, such as those found within spreadsheets, as well as deterministic rule-based processes and software where there are no statistical, economic, or financial theories underpinning their design or use.

The scope note on AI (SR 26-2 attachment, footnote 3; the first two sentences also appear in Bulletin 2026-13):

> Generative AI and agentic AI models are novel and rapidly evolving. As such, they are not within the scope of this guidance. Nonetheless, a banking organization's risk management and governance practices should guide the determination of appropriate governance and controls for any tools, processes, or systems not covered in this document. However, the principles described in this guidance apply to traditional statistical and quantitative models and non-generative, non-agentic AI models.

The guidance also says it "is expected to be most relevant to banking organizations with over $30 billion in total assets" and that it "does not set forth enforceable standards or prescriptive requirements".

Sources, read on November 15, 2026:

- SR 26-2 letter and attachment: https://www.federalreserve.gov/supervisionreg/srletters/SR2602.htm and https://www.federalreserve.gov/supervisionreg/srletters/SR2602.pdf
- OCC Bulletin 2026-13: https://www.occ.gov/news-issuances/bulletins/2026/bulletin-2026-13.html
- SR 11-7 attachment, for history only, now superseded: https://www.federalreserve.gov/boarddocs/srletters/2011/sr1107a1.pdf

## What that means for this package

Read literally, the pieces fall in different places.

| component | what it is | where it falls |
|---|---|---|
| the LLM agent that proposes payments | agentic AI | outside SR 26-2 by footnote 3; governed by the institution's own risk management and governance practices |
| `policy.evaluate` rules (limits, account match, provenance, invoice match, duplicates, callback holds, dual control) | deterministic rule-based software | excluded from the definition of "model" |
| `detectors.robust_outlier` (median and MAD score) | a simple statistical estimate | arguably a model under the definition, though a small one; a reasonable reading is to inventory it and document the choice of threshold |
| `evals` suite | test harness | evidence, not a model |

So the guard is mostly not a model, and the thing it guards is out of scope. Footnote 3 does not leave agentic AI ungoverned; it sends it to the institution's own practices. This package is meant to be one of the controls those practices point to, and the notes below are written in that spirit. Each is a suggestion an engineering team can act on, not a requirement drawn from the guidance.

## Suggested practices

**Inventory both.** Record the agent (model version, prompt and tool configuration, who owns it) and the guard (version, policy thresholds, who can change them) as separate entries. A policy change is a change to a control and deserves the same review as a code change.

**Keep the control independent of the thing it controls.** Nothing in `moneyguard` calls a model. Keep it that way: a second model that "reviews" payments shares failure modes with the first, including prompt injection through the same documents.

**Test with adversaries, deterministically.** `python -m moneyguard eval` gives the same numbers every run for the same code and policy. Run it in CI and treat a rise in "lost" as a failed build. Add your own scenario families as your agent's tools change.

**Report residual risk honestly.** With diligent approvers, the shipped suite still loses money in `split_to_evade`: the first pieces of a split look exactly like normal payments, and no rule can know otherwise until the aggregate crosses a threshold. With rubber-stamp approvers, every control that ends in "a person approves" fails, and only the callback and the hard denials hold. Put those numbers in front of whoever signs off on the agent.

**Document thresholds and their reasons.** Defaults in `Policy` suit a small business paying vendors. A bank's treasury agent needs its own numbers; write down why each one was chosen and review them on a schedule.

**Monitor.** Log every `Decision` (the guard's audit list is the starting point). Track hold rates, approval rates per approver, time to callback, and how often `unknown` payments occur. An approver who approves everything is a finding.

**Keep humans able to say no.** Holds must be easy to reject, and a failed callback freezes the payee. Do not add a code path that releases holds automatically on a timer except for pure cooling-off periods.
