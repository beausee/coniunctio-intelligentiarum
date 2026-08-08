# Contributing to Coniunctio Intelligentiarum

Thank you for wanting to make the union stronger. This project grows by more minds on it — see the
invitation in the [README](README.md#an-invitation--help-it-grow).

## Where changes land — the two repositories

Coniunctio is developed in a **private canonical harness** and published here as a **generated
artifact**: each release is produced from the canonical source — scrubbed, gate-checked, and pushed
as a fresh snapshot. Nothing in this repository is hand-edited in place. What that means for a
contribution, stated plainly so nothing surprises you:

- **Your pull request improves the public artifact.** It is reviewed here, merged here, and credited
  here — the public repository is a real project, not a mirror you can't touch.
- **The canonical harness adopts a contribution only after the maintainer's review** finds it better
  than what the canonical has — the same adopt-and-improve discipline the harness applies to any
  prior art. Nothing flows from public to canonical automatically, and no external change executes
  anywhere private before that human review. (These hooks run inside their adopters' repositories —
  this posture is a security boundary, not a formality.)
- **An adopted change ships back out in the next generated release.** If a release supersedes the file
  your PR touched, the maintainer reconciles — adopted improvements are not lost.

## The flow

1. **Open an issue first** for anything non-trivial — describe the problem, or the mechanism you'd add.
   The friendliest contribution is often just "here's where it broke for me" or "here's how I do this
   differently."
2. **Fork → branch → pull request.** Outside contributions come in as pull requests from your fork; the
   maintainer reviews and merges. Nothing lands without that review.
3. **Sign the CLA.** The first time you open a PR, you'll be asked to agree to the
   [Contributor License Agreement](CLA.md) so your contribution can be safely maintained and
   relicensed if the project's license ever needs to evolve.

## Heads-up: the gate will block your first commit — here's how to pass it

This repository gates its own hooks. A commit touching `scripts/harness-gates/`, `.claude/`, or
anything else risk-triggering is blocked unless it carries a **verification record** that binds to
your diff. That is the mechanism working, not a bug — and it takes one file to satisfy.

Copy [`docs/status/verification/example.json`](docs/status/verification/example.json) to
an internal verification record, fill it in, and **stage it in the same commit**:

| Field | What it must contain |
|---|---|
| `diff` / `files` | Every risk-triggering path in your commit, named. The gate checks each one appears. |
| `checks` | What you actually ran (non-empty). |
| `evidence` | The output or a pointer to it (non-empty — an empty record is a rubber stamp, and is rejected). |
| `date` | ISO date, within `record_max_age_days` (default 3) — evidence is written *for* a change. |

Records are read from the git **index**, so stage the final version; repairing the file on disk after
staging does not count. If the gate is simply wrong for your change, put `[gate-ok: your reason]` in
the commit message — it's the deliberate escape hatch, and it's logged so its use stays visible.

## What makes a good change

- **A mechanism beats a rule.** If your improvement is enforcement, prefer something structural over a
  stronger prohibition. (This is the whole thesis — see [`docs/design/`](docs/design/).)
- **Prove it.** Code changes to the hooks should keep `python3 scripts/harness-gates/gate_test.py`
  and `python3 scripts/harness-gates/commit_gate_test.py` green, and add a case when you add
  behavior. The tests run against a real throwaway git repo, not mocks — please keep it that way.
- **Be honest about limits.** If something is weak or unfinished, say so in the docs. Honesty about
  edges is a feature here, not an embarrassment.
- **No secrets, ever** — not in code, tests, commits, or issues.

## Reading the internal reference codes

You will see short codes in comments and docstrings: `ADR 0011`, `D13`, `D30`, `FC-003`, `O1`, `TC-1`,
and phrases like "security review M4". These cite the maintainer's own decision log, design records
and failure-class registry. **Those documents are not published, so the codes do not resolve** — and
that is deliberate, not an oversight.

They are kept because they are honest provenance: they mark a line as backed by a recorded decision
rather than a whim, and they let the maintainer trace a public line back to the reasoning that
produced it. Treat them the way you would a citation to a book you do not own — evidence that
something was decided, not an instruction you need to follow. Nothing in this repository depends on
your being able to read them, and every rule they cite is also stated in full where it is enforced.

Two things worth knowing if you are tempted to clean them up:

- One family is **not** an internal code at all. `D1`–`D9` inside `scripts/qas/verify.py` are the
  names of the definition-of-done checks that tool implements, and they are part of the shipped
  product. Any blanket rule against `D`-numbers breaks the tool to hide a handful of citations.
- A release did try rewriting the codes into descriptive titles. It was reverted, and the reason is
  worth inheriting: substituting a citation is a change of *meaning*, so a pattern-based pass over
  every file at once produced ungrammatical sentences, a comparison table whose four distinct rows
  became four identical ones, and — because the titles named the private documents — a much larger
  disclosure than the codes it replaced. If these are ever made legible, the way to do it is one
  added glossary file, written by hand.

## Style

Stdlib-only and portable for the hooks (any `python3`). Document the *why* and the gotchas, and keep
comments in sync with the code in the same edit.

By contributing, you agree your contributions are licensed under [Apache-2.0](LICENSE).
