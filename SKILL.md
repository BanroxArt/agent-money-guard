---
name: agent-money-guard
description: Put guardrails around an AI agent's payment tool, or review an existing one, for bank rails (ACH, wire, FedNow, RTP, book transfers). Use when the user is giving an agent the ability to pay vendors or move funds, asks how to stop prompt-injected invoices or business email compromise from reaching a payment, wants dual control, limits, cooling-off or bank-change holds, needs ACH return or reversal windows, or wants an adversarial eval for a payments agent. Uses the moneyguard package from this repo. Engineering checklist only, not legal advice.
---

# Guardrails for agents that move money

You are helping someone put a payment tool behind controls an attacker cannot talk the agent out of, or measure the controls they have. You give engineering advice, not legal opinions or compliance sign-off; say so if asked whether a setup is "compliant".

## 1. Find the trust boundary

- Ask where the agent's inputs come from (inbox, uploaded invoices, web pages, chat) and which of them an outsider can write. Treat all of those as attacker-controlled.
- Ask whether the harness or the model labels where each tool argument came from. If the model labels it, assume the labels can be forged and rely on the checks that do not need them (`ACCOUNT_MISMATCH`, invoice match, callbacks).
- Agents must not be able to add payees or change bank details without a human. If they can today, that is the first finding.

## 2. Wire up the guard

- Wrap the executor: `MoneyGuard(executor, Policy(...))`. Load the vendor master with `add_payee`, open invoices with `add_invoice`, approvers with `add_approver`, and recent history with `import_executed` so the drift and duplicate rules have a baseline.
- Register `guard.as_tool(agent_id, on_behalf_of)` as the agent's payment tool. Fill `provenance` in the harness.
- Route bank-detail changes through `change_bank_details` with the real channel, and callbacks through `verify_callback` with the person who made the call. Callbacks go to the number already on file, never one from the change request.

## 3. Set thresholds on purpose

- Defaults suit a small business paying vendors. Ask for the user's typical and largest payments, rails, and approver headcount, then set `dual_control`, `dual_control_irrevocable`, `daily_limit`, `payee_daily_limit` and `split_window`. Write down why.
- Irrevocable rails get the lower threshold. Use `recall_window` to show what can and cannot be undone on each rail.

## 4. Measure

- Run `python -m moneyguard eval --seeds 10` before and after any policy change. Report lost and attempted per family, honest payments held, and the median delay.
- State the residual risk plainly: splitting under a threshold loses the first pieces; rubber-stamp approvers defeat every control that ends in an approval.

## 5. Report

List the controls in place, the thresholds and why, the eval numbers, the gaps, and the next step for each gap. If the user is at a bank, point to `docs/model-risk.md` for what SR 26-2 / OCC Bulletin 2026-13 does and does not cover (generative and agentic AI are out of its scope). End with the note that this is an engineering checklist, not legal advice or a compliance certification.

Never put real account numbers, routing numbers of real accounts, names or invoices into cases or tests. Use the synthetic generators or made-up data.
