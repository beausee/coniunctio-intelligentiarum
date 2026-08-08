---
name: no-unfalsifiable-confirmation
trigger: You are about to report success, or render an empty result — and a failure would look identical.
family: verify
maturity: seed
---

**What it is** — A confirmation the user has no way to disprove is worse than no confirmation, because
it actively spends their trust. Two everyday code shapes manufacture them: **a discarded write result**
(the success message is emitted whether or not the write landed) and **a read that degrades to a
plausible empty value** (a failed query renders as a legitimate-looking empty list). In both, the good
and bad outcomes are *observationally identical*, so no amount of user attention can catch the bug —
and no test that only exercises the happy path will either.

**When to reach for it** — Before writing any user-visible "done ✓", any `catch → default`, any
`unwrap_or_default()` / `?? []` / `except: pass` on a read path; and when reviewing a seat's own claim
that a task succeeded. Generalises well past storage: any gate, verifier or status line that cannot
distinguish *verified* from *unverifiable* is the same defect wearing different clothes.

**How to run it** — (1) sweep for discarded results on user-visible actions (`let _ = write(...)`,
un-awaited promises, ignored error returns); (2) sweep for reads that collapse errors into an
empty-but-valid value; (3) apply the rule: **a success message is emitted only after the storage layer
confirms**, and **"empty" and "unreadable" must never render the same**; (4) for each confirmation you
emit, ask "what would the user see if this had failed?" — if the answer is "the same thing", it is not
a confirmation, it is decoration.

**When it MISLEADS** — Do not overcorrect into alarm fatigue: an *expected* empty set is legitimate and
must stay quiet. The distinction is between "we looked and there is nothing" and "we could not look" —
surface the second, not the first. Also beware the inverse fix, propagating raw errors into the UI;
the requirement is that the two states be *distinguishable*, not that failure be loud.

**Evidence log**
- 2026-07-28 — **a downstream project**: a feature reported « added ✓ » while the write was failing, because the
  command did `let _ = write(...)` and returned nothing, so the frontend's `await` could never reject;
  meanwhile the read's `.unwrap_or_default()` rendered the failing query as an empty list. A broken
  write and a successful one were indistinguishable, and so were an empty collection and an unreadable
  one. Reported to this repo via the cross-project mailbox.
- 2026-07-29 — the same shape, found in a *test* rather than in product code, in this repo: the
  push-gate suite's `C1b` asserted "a record added on top lets the range push" and **passed while that
  exact behaviour was broken**, because it dated the record and the commit both today. A green test
  that would be green either way is an unfalsifiable confirmation. Fixed by backdating the commit five
  days (C8b) and mutation-verifying that the assertion can actually fail.
  ↳ links: [[independence-verification]] · [[differential-testing-vs-external-oracle]]
