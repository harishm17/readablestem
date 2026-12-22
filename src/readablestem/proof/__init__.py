"""The public proof's recorded run: its pins and hashes, checked by `readablestem proof --check`.

A proof set (`proof/sets/*.json`) names OpenStax sections and pins their answer key by
SHA-256; the recorded run it names is under `proof/bundles/`. The run was made, and is
replayed into PROOF.md, by the code at the tag `proof-heldout-2026-10` (docs/proof.md).

- `registry`: proof sets and pins; `bundle`: the recorded run on disk; `check`: the command;
- `replay`: recorded model answers looked up by key (`eval.answers` answers from them);
- `errors`: exit codes.
"""
