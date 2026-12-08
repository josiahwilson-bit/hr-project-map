# v0.4.0 release notes (DRAFT — for review before tagging)

**HR-PM Map v0.4.0** — Project intake + human review workflow

Target commit: `8323787fa74def49de6ff3105a649c4f88e5f839` (main HEAD, verified 2026-09-28)

## What's new in v0.4.0

- **Structured project intake**: stage a project request (explicit requester,
  explicit scope, description); approval creates exactly one project;
  duplicates refused.
- **Human review workflow**: task lifecycle extended to
  `Submitted → Under Review → Accepted → Completed → Verified`, with
  `Under Review → Rejected` as a **terminal** branch. Rules enforced:
  review requires a named active reviewer; rejection requires a recorded
  reason; acceptance emits an audit event; a rejected task cannot be
  reopened — rework is a new task referencing the original.
- Carried forward: data model (v0.1), milestones + JSON↔SQLite sync + `hrpm`
  CLI + evidence-gated completion (v0.2), append-only audit trail + read-only
  dashboard queries (v0.3).

## Tests

- **49/49 tests passing** — stdlib `unittest` only, no dependencies.
- Executed 2026-09-28 on the v0.4.0 tree (`python3 -m unittest discover -s tests`).
- Passing tests establish behavior in the test environment only.

## Scope and status

- Local-first SQLite + Python 3.8+, zero-cost stack. No external integrations,
  no production deployment, no HR automation.
- Per the project's own register: INTEGRATION NOT ESTABLISHED; RUNTIME NOT
  OBSERVED; EVIDENCE / VERIFICATION NOT ESTABLISHED; DEPLOYMENT NONE;
  PROMOTION NONE.
- License: MIT.

## Installation / quickstart

See README.md quickstart (Python 3.8+ stdlib only):

```bash
python3 -c "from src.db import init_db; init_db('hrpm.db')"
./hrpm intake create --title "..." --scope "..." --requester <PERSON_ID> --description "..."
```

---
*Draft prepared 2026-09-28 for owner approval. Nothing released yet.*
