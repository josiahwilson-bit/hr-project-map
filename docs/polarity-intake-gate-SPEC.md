# Polarity-Aware Intake Gate — Spec (Idea 1)

**Status:** SPEC ONLY. No implementation authorized.
**Date:** 2026-10-11
**Source idea:** generalize the financial classifier's polarity logic
(`~/workspace/workstreams/financial-classifier-daemon/classify.py`)
into the hr-project-map intake flow (`src/intake.py`).

## 1. Current state (verified in code)

- `src/intake.py::create_intake(db_path, title, scope, requester_id,
  description=None)` inserts into `intakes`
  `(id, title, scope, description, requester_id, status, created_at)`
  with status `'Pending'`. Lifecycle: `Pending → Approved | Rejected`
  (both terminal; decided intakes are never re-decided; approving creates
  exactly one project).
- Intake stores title/scope/description **verbatim with zero content
  analysis**. A disciplined proposal and an undisciplined claim look
  identical until a human reads them.
- `classify.py` already implements the polarity primitive the gate needs:
  a rule fires on a positive assertion (`REVENUE_CLAIM`, `SPEND_RISK`),
  then gets **downgraded** when negation/discipline/gate language appears
  within a 400-char window (`REVENUE_SAFE`, `GATE_NEARBY` →
  `REVENUE_DISCIPLINED`, `SPEND_GATED`). Positive assertion vs.
  qualified assertion is exactly assertion polarity.

## 2. Design

### 2.1 New module: `src/polarity.py`

Extract the engine from `classify.py` into a reusable form:

- `POLARITY_RULES`: list of `(kind, pattern, severity)` — same shape as
  `RULES` in classify.py, but domain-general:
  - `CLAIM_UNDISCIPLINED` — positive assertion of outcome/value without
    evidence or qualification nearby (generalizes `REVENUE_CLAIM`).
  - `RISK_UNGATED` — cost/commitment/risk language without an approval
    gate nearby (generalizes `SPEND_RISK`).
  - `CLAIM_DISCIPLINED` — assertion with negation, qualification, or
    evidence-gate language nearby (generalizes `REVENUE_DISCIPLINED`).
  - `GATE_HEALTHY` — explicit gate/approval/$0/human-review language
    (generalizes `BUDGET_GATE_OK`).
- `score_text(text) -> {verdict, findings}`: runs rules, applies the
  nearby-window downgrade (keep the 400-char window; it is proven),
  returns an overall verdict:
  - `DISCIPLINED` — no undisciplined/risk findings survive downgrade.
  - `NEEDS_EVIDENCE` — ≥1 `CLAIM_UNDISCIPLINED` or `RISK_UNGATED`
    survives. Each finding carries file/line-equivalent (here: which
    field — title/scope/description — and the matched text).
- The financial classifier keeps its own `RULES`; it becomes **one rule
  pack** among several. `polarity.py` is the engine, packs are the
  policy. The daemon is untouched.

### 2.2 Schema change: `intakes` table

Add nullable columns (non-breaking; existing rows score as unscored):

- `polarity` TEXT — `DISCIPLINED` | `NEEDS_EVIDENCE` | NULL (unscored).
- `polarity_detail` TEXT — JSON list of surviving findings
  (field, kind, severity, match).

Migration: `ALTER TABLE intakes ADD COLUMN ...` guarded by
`PRAGMA table_info` check, same pattern as prior schema evolutions.

### 2.3 Flow changes in `src/intake.py`

- `create_intake`: after validation, score `title + scope + description`
  via `polarity.score_text`; store verdict + detail. Scoring **never**
  blocks creation and **never** changes status — a `NEEDS_EVIDENCE`
  intake is still `Pending`, just flagged.
- New: `rescore_intake(db_path, intake_id)` — re-run scoring (for rule
  updates). Pending intakes only; decided intakes are never re-decided
  (existing invariant preserved).
- `approve_intake` / `reject_intake`: unchanged signatures. If the
  intake is flagged `NEEDS_EVIDENCE`, approval proceeds normally but
  the approval path **logs the flag acknowledgement** — the reviewer
  saw the polarity finding and decided anyway. This keeps the human
  as the sole decision authority while making the finding impossible
  to miss. (Implementation detail: record in the audit event already
  emitted on acceptance per `src/review.py` conventions.)

### 2.4 CLI changes (`hrpm` intake subcommands)

- `hrpm intake create ...` — prints polarity verdict after creation,
  e.g. `Created intake 'X' (a1b2c3) [Pending, polarity: NEEDS_EVIDENCE
  — 2 findings]`.
- `hrpm intake list [--status STATUS] [--polarity VERDICT]` — new
  optional filter.
- New: `hrpm intake queue` — lists `Pending` intakes ordered for review:
  `DISCIPLINED` first, `NEEDS_EVIDENCE` last, oldest-first within each
  band. **This is the team-sequencing primitive**: reviewers work the
  queue top-down; coaches see exactly why their item sits where it does.
- New: `hrpm intake rescore INTAKE_ID`.

### 2.5 Coach protocol hook (Idea 2 interface)

Coaches submit through the same `intake create`. Convention (not code):
the description carries a polarity self-tag —
`POLARITY-SELF-TAG: DISCIPLINED` plus the evidence reference. The
scorer verifies the self-tag against the text. Match → flows. Mismatch
→ `NEEDS_EVIDENCE` with a `SELF_TAG_MISMATCH` finding. No new code
beyond the finding kind; the convention lives in `docs/workflow.md`.

## 3. Governance invariants (non-negotiable)

1. **Classification is a finding, never a decision.** Only
   `approve_intake` / `reject_intake` by an active human reviewer change
   status. This preserves the standing doctrine (FINDING ≠ OBLIGATION,
   RESEARCH ≠ REQUIREMENT).
2. **Decided intakes are never re-decided** — existing invariant,
   untouched. `rescore` refuses terminal intakes.
3. **Approval of a flagged intake is allowed** — the gate informs, it
   does not veto. A veto would convert the classifier into an
   authority, which it is not.
4. **Rules are data, not code paths** — adding a rule pack never changes
   the lifecycle state machine.

## 4. Tests

New `tests/test_polarity.py` (stdlib unittest, matching repo convention):

- Positive assertion without qualification → `NEEDS_EVIDENCE`.
- Same assertion with negation nearby ("no revenue until verified
  payment") → `DISCIPLINED` (regression guard for the classifier's
  proven polarity behavior).
- Gate language nearby downgrades risk findings.
- `create_intake` stores verdict; decided intakes refuse `rescore`.
- `intake queue` orders disciplined before flagged.

## 5. Out of scope

- No changes to `src/review.py`'s reviewer-identity rules.
- No automatic approval, rejection, or notification on any verdict.
- No changes to the financial classifier daemon (it keeps its own rules;
  the engine extraction is copy-adapt, not a shared import — the daemon
  must stay dependency-free and frozen).
- Idea 3 (polarity optimization loop from review history) is a separate
  spec.

## 6. Acceptance

Spec accepted when the owner confirms the four invariants in §3 and the
`intake queue` ordering rule in §2.4. Implementation needs separate
authorization.
