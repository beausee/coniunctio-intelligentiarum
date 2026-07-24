# Contributing to Coniunctio Intelligentiarum

Thank you for wanting to make the union stronger. This project grows by more minds on it — see the
invitation in the [README](README.md#an-invitation--help-it-grow).

## The flow

1. **Open an issue first** for anything non-trivial — describe the problem, or the mechanism you'd add.
   The friendliest contribution is often just "here's where it broke for me" or "here's how I do this
   differently."
2. **Fork → branch → pull request.** Outside contributions come in as pull requests from your fork; the
   maintainer reviews and merges. Nothing lands without that review.
3. **Sign the CLA.** The first time you open a PR, you'll be asked to agree to the
   [Contributor License Agreement](CLA.md) so your contribution can be safely maintained and
   relicensed if the project's license ever needs to evolve.

## What makes a good change

- **A mechanism beats a rule.** If your improvement is enforcement, prefer something structural over a
  stronger prohibition. (This is the whole thesis — see [`docs/design/`](docs/design/).)
- **Prove it.** Code changes to the hooks should keep `python3 scripts/harness-gates/gate_test.py`
  green, and add a case when you add behavior. The test runs against a real throwaway git repo, not
  mocks — please keep it that way.
- **Be honest about limits.** If something is weak or unfinished, say so in the docs. Honesty about
  edges is a feature here, not an embarrassment.
- **No secrets, ever** — not in code, tests, commits, or issues.

## Style

Stdlib-only and portable for the hooks (any `python3`). Document the *why* and the gotchas, and keep
comments in sync with the code in the same edit.

By contributing, you agree your contributions are licensed under [Apache-2.0](LICENSE).
