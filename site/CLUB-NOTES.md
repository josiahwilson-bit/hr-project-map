# HR-PM Map — Site & Testers' Club Notes

Recorded 2026-10-12 (owner approved). Local notes for the project
site in this folder; nothing here is published by being written.

## Site design

- **Model chain graphic.** Render the chain — Person →
  Responsibility → Project → Task → Deliverable → Evidence →
  Verification → Completion — as a diagram (Mermaid) on the site
  and in the repo README, where GitHub renders it natively.
- **Playable evidence gate.** A small in-page demo (no server):
  a sample task whose "Mark complete" refuses until an evidence
  item is attached. The visitor feels the product's thesis in
  under a minute.
- **Live status strip.** Latest release, test count, and recent
  audit-style entries, generated from the repository — dynamic
  because it is true.
- **Testers' wall.** A public log of independent first-use
  reports: name (as the tester gives it), date, what they ran,
  what broke. Evidence-format social proof; no testimonials, no
  star quotes, no invented numbers.

## Club dynamics (testers' club)

- **Initiation rite:** `./demo.sh`. Run the demo, post your
  output — that is joining. Lowest possible bar, real artifact.
- **Ladder:** tester → bug reporter → contributor. Each step is a
  record (a report, an issue, a patch). No points, no badges with
  exchange value, no token (consistent with the FETCH token
  boundary, D-21).
- **Rhythm:** "First-use Friday" — maintainer reviews new tester
  reports weekly and answers in the open. The club runs on
  response speed, not features.
- **Venue:** this repository's GitHub Discussions (when account
  access is in order) doubles as the rehearsal room for FETCH
  OPEN's club dynamics (doors, records, review habits) — practice
  there, evidence first.

## Honesty constraints

- Traction is NOT ESTABLISHED until independent testers exist;
  the wall stays empty rather than padded.
- Nothing on the site claims users, adoption, or endorsement
  beyond recorded evidence.
