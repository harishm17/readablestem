# ADR 0011: The calibrated flag policy is withdrawn

| Field | Value |
|---|---|
| Status | **Accepted 2026-12-05** |
| Date | 2026-12-05 |
| Decider | the maintainer of the plan (product and build decisions handed over 2026-11-10) |
| Replaces | `docs/eval-flag-policy.md` (deleted; its numbers stay in the changelog and `docs/eval.md`) |

## Decision

An accepted equation is never made a required decision because it "looks like" readings that were
wrong. `pipeline/flag_policy.py`, `eval/flag_features.py`, the `FLAG_POLICY` setting, the fitted
constants and the held-out record are deleted. A mark asks a person only for a reason that was
checked.

## Why

On held-out equations the rule asked about 25 and 4 were wrong. Six of seven decisions it added spent
a person's attention on a reading that was right. The features were content-free numbers, so a
reviewer was told "readings of this kind are wrong more often than ...", which is not a reason about
this equation.

## What stays

Stored results that carry the check `equation.flag_policy` (code `flag_policy`) still load and
still show their sentence (`web/messages.py`).
