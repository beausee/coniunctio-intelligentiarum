---
name: test-the-upgrade-path-not-the-end-state
trigger: A change alters how something is BUILT (schema, config, install, sync) and every test constructs it fresh.
family: verify
maturity: seed
---

**What it is** — When a system can be reached by two routes — **built fresh** vs **upgraded from an
older state** — a test suite that only ever builds fresh verifies one of them and silently claims
both. The end state is identical in the test and different in the world, so the suite is not weak, it
is *aimed at the wrong artifact*. Assert the two routes are indistinguishable, rather than asserting
the fresh route is correct.

**When to reach for it** — Anything with an install base and an evolution mechanism: DB schema +
migrations, config-file versions, a template that both bootstraps new projects *and* syncs into
existing ones, cache/index formats, serialized state. The tell is a test helper named something like
`make_fresh_x()` used by 100% of cases.

**How to run it** — (1) build the artifact BOTH ways in the suite: a fresh construction, and an old
literal fixture plus the upgrade applied; (2) assert the two are equivalent, not merely that each is
non-broken; (3) make the fixture a **literal frozen copy** of the old shape — never regenerate it
from current code, or it silently tracks the thing it is supposed to hold still.

**When it MISLEADS** — *Shape equality is not equivalence.* Structural introspection routinely omits
constraints and invariants: `PRAGMA table_info` does not report CHECK constraints, so a constraint
dropped on the migrated path passes a column-by-column comparison. Assert behaviourally instead —
attempt a violating operation on both and require both to reject it. Also note ordering asymmetries
the upgrade path cannot fix (SQLite `ADD COLUMN` only appends, so a column declared mid-table in the
fresh schema leaves the two paths with different column orders — declare new columns last).

**Evidence log**
- 2026-07-28 — **a downstream project** shipped a cross-dossier dictionary whose two new columns reached `schema.sql`
  but were never registered in the additive-migration table. The feature was **completely dead on
  every pre-existing database** and fine on every new one, so **100% of tests passed** — every test
  builds a fresh DB. Found only by driving the real app against a real old database. Reported to this
  repo via the cross-project mailbox; the two "when it misleads" notes are theirs, learned the hard way.
- 2026-07-29 — recognised as the same shape as a live defect *here*: a subsystem's CODE was synced into a project
  while the design note it cites was not, so six shipped files pointed at a document that was
  not there. The
  template is verified as a fresh bootstrap; the **sync path into an existing project is the untested
  route**, and it is the route that carries the install base.
  ↳ links: [[independence-verification]] · [[differential-testing-vs-external-oracle]]
