# REVIEW.md — canonical template (2026-11-28; sync shared sections with `scripts/sync-review-md`)

> Instructions for anyone reviewing a pull request in this repository — human, agent, or automated reviewer (CodeRabbit included). AGENTS.md and CLAUDE.md hold the rules for writing code here; this file holds the rules for reviewing it. Keep it short. When a review comment recurs, or a bug escapes review, add the lesson here as one dated line — this file is the reviewer's memory.
>
> Shared sections above "Project-specific" are rewritten from Fleet `shared/templates/REVIEW.md` by `scripts/sync-review-md`. Do not edit them by hand in a product repo: change the template, then sync. The "Project-specific" and "Lessons" sections are preserved.

## How to report
- Open with a summary: what the change does, how many findings, by class. If there are no findings, say "No issues" explicitly.
- Tag every finding: **Important** (must fix before merge), **Nit** (optional polish, never blocks), **Pre-existing** (not introduced by this change — report once, in the summary only).
- Cite file and line for every finding. Never guess a filename. Reproduce or trace the failure before claiming it; an unverified suspicion is a question, not a finding.

## What counts
- A real finding is: incorrect behavior, a broken invariant, data loss or corruption risk, a security exposure, or a violation of a rule in AGENTS.md, CLAUDE.md or this file.
- Not findings: formatting and style covered by the project's formatters/linters, naming taste, "could be written differently" without a concrete cost. The linter's job is not the reviewer's job.
- One round-trip rule: an agent author pays a full commit + re-review cycle for every comment. Post only what is worth that cost; group small observations into the summary instead of scattering inline nits.

## Evidence and challenge (2026-12-07, proposal `docs/proposals/2026-12-07-challenger-auditor-done-gate.md` in Fleet)
- **Auditor line.** Every review report quotes the real output of the commands it relies on: the test command and its result, as printed. "Tests pass" with no output is not evidence. On a sensitive path or a risk pull request, the reviewer runs one quoted command again before the merge and quotes that second output.
- **Challenger seat.** A **risk pull request** is one whose diff changes code in one of three classes: a parser (code that reads a structured input and builds data from it; a script that only calls a library parser such as `json.load` with no logic around it does not count), a gate or veto (code whose output allows or blocks something), or code that an evaluation bench in the repository measures. Docs, rule text, config values and data files never count. On a risk pull request, the cycle adds a Challenger: a model from a **different provider than the author**, whose only mandate is to write tests designed to make the code fail, run them, and attach the command and its output. A failing Challenger test is a finding. **No merge until the Challenger tests are committed in the pull request and pass on the final commit.** Grok 4.7 (Grok Build) may sit as the Challenger when a cross-provider seat is needed and the usual three providers are not all available (see Fleet `shared/skills/council`).

## Convergence rules (hard)
- At most **3 review cycles** on a pull request. Re-review covers **only the new diff** since the last review. Never re-report an issue already raised. When a finding is a class of bug, name the class so the author fixes the category, not the instance.
- A cycle counts against the limit when it reports at least one **Important** finding (see the severity table). **Nit**-only rounds do not consume a cycle. Map other tools' labels through the table before you decide whether a cycle is spent.
- **If the problem is still not fixed after the 3rd cycle, convene an AI council** — run the council skill from the fleet's skill stack (Fleet `shared/skills`) on the pull request: the council examines the change, the findings and the failed cycles, and works the PR to a resolution. **The council's decision is final** — it closes the review; no further cycles, no appeal to the owner for that dispute. One case differs (owner, 2026-12-08): when the council ends 3 rounds without agreement, there is no decision. The council then stops, and the owner decides what comes next.

## Severity mapping (one table for the 3-cycle limit)

Use this table so every reviewer and bot spends cycles the same way. The left column is this file's tag. Only **Important** (and equivalents) can block a merge or consume a review cycle.

| REVIEW.md | sol-loop | council score | Codex cloud / `/review` | Claude `/code-review` | GitHub Copilot | CodeRabbit |
|---|---|---|---|---|---|---|
| **Important** (must fix) | `blocker`, `should` | ≤7/10, or any finding the delegate marks as blocking | P0, P1, and P2 that reports a behavior-changing defect (incorrect behavior, broken invariant, data loss, security exposure) | Blocking / must-fix findings the built-in surfaces from this file | Blocking comments; "Needs a closer look" process gaps that map to a missing REVIEW.md gate | Critical, Major (or "potential issue" that is a real defect) |
| **Nit** (never blocks) | `nit` | polish only; score still reported | style-only P2, P3 | Non-blocking suggestions | Suggestions / nitpicks | Minor, nitpick, style-only |
| **Pre-existing** | out of scope / decline | mention in summary only | Pre-existing | Pre-existing | Pre-existing | Pre-existing / not introduced |

When a tool has no tag, map by effect: would you block the merge? → Important. Optional polish? → Nit.

## Tiered review policy

Claude Code's built-in `/code-review` follows this repository's root `REVIEW.md` on the default branch ([changelog](https://claude.com/changelog/code-review-follows-review-md)). Prefer it when you want that single-pass local review. Prefer Fleet `two-axis-review` when you want Standards + Spec in parallel. They are different tools; do not conflate the names.

| Diff class | Who reviews | Extra gates |
|---|---|---|
| **Docs / config / data only** (no executable logic, **and no sensitive path**) | Advisory bots only (Copilot, Codex cloud, Bugbot, CodeRabbit). No agent review loop required. | None beyond required CI. |
| **Sensitive path** (see definition below) | Advisory bots **plus** a human reads the diff before merge. A bot pass is never approval. If the diff also has executable logic, apply Ordinary or Risk too. | Human read of the sensitive-path diff. |
| **Ordinary code** | One **cross-provider** reviewer (author's provider ≠ reviewer's) + the project's tests. | Auditor line with quoted test output. |
| **Risk pull request** (parsers, gates/vetoes, code under a bench — see Evidence and challenge) | Challenger seat **and** Claude `/code-review` at **ultra** (or high/max effort if ultra is unavailable) **and** a security review via Codex cloud or the local fallback (see note below). | Challenger tests committed and green on the final commit; Auditor re-run. |
| **Deadlock after 3 cycles** | `council` skill only. | Council decision is final (or owner after 3 council rounds without agreement). |

**Sensitive paths** = every path listed under this repo's Project-specific "Sensitive paths", **plus in every repo:** CI/CD (`.github/workflows/` and other CI config), auth/secrets/credentials config, infrastructure/deploy config, `.coderabbit.yaml`, and the review-rules files themselves (`REVIEW.md`, `AGENTS.md`, `CLAUDE.md`, `.cursor/BUGBOT.md`). **Exception:** a mechanical sync of Fleet's shared review text counts as human-reviewed once the Fleet PR that changed it was owner-approved, so synced `REVIEW.md` / `AGENTS.md` / `BUGBOT.md` changes need no extra human look in each product repo.

Bots stay advisory: never required checks, never block merge by themselves (Fleet `shared/CLAUDE.md`, section "REVIEW.md").

**Codex security review — cloud comment or local fallback; never in a PR description.** The phrase that starts a Codex cloud task is an at-mention of `codex` (the GitHub login) plus `security review`. Post that **only** as a **pull-request comment**, on a **risk** pull request, and **only** in a repository that has a Codex cloud environment. **Where the repo has no Codex cloud environment,** the **reviewer seat** (not the PR author; a provider other than the author's) runs a security-focused review locally instead: `codex review --base <base-branch>` (e.g. `origin/main`), or the Fleet `sol-loop` skill with an explicit security focus (injection, authn/authz, secrets, path traversal, unsafe deserialization, data exposure, trust boundaries), or the Fleet `council` skill with security as the stated focus. Quote the command and its output in the PR (Auditor line). Map findings through the severity table. A literal at-mention of `codex` anywhere in a PR title, description, template, or agent-written PR body is read by `chatgpt-codex-connector` as a task request (seen on eb-agentic-template #32 and code-review-workflow #3). When writing about the step in docs, templates or PR bodies, say "Codex security review" or wrap the whole phrase in backticks — never leave a bare at-mention of `codex` in those places.

## Project-specific
- What "failure" means in this project: a gate that should block allows; a verification record that rubber-stamps (empty evidence, unbound paths); secrets or credentials committed; hooks/`core.hooksPath` silently disabled; claiming tests passed without running them.
- Sensitive paths — always a careful human look, never agent-only approval: `scripts/harness-gates/`, `scripts/git-hooks/`, `scripts/secret-scan.sh`, `scripts/prompt-guard/`, `scripts/qas/`, `scripts/learning/`, `.claude/` (esp. `harness-gates.json`, settings), `docs/status/verification/`, any `.env` / secrets paths.
- Risk paths (Challenger seat; parsers, gates and vetoes, code under a bench): `scripts/harness-gates/{commit_gate,verification_gate,push_gate,session_gate}.py` (gates/vetoes + record binding); `scripts/secret-scan.sh` and `scripts/prompt-guard/` (detectors over natural input); `scripts/qas/{verify,run_suites}.py` (done-verifier / suite runner).
- Paths to ignore: pure docs under `docs/design/`, `docs/strategies/`, `docs/readme/`, `CHANGELOG.md`, `LICENSE`, `CLA.md` — unless they change a rule the gates enforce.
- Conventions reviewers must enforce (from AGENTS.md / CLAUDE.md): no secrets in source/prompts/logs; verification evidence bound to the diff on risk triggers; no self-approval for risky changes; human owns merge/deploy; stdlib-only portable hooks; never claim tests passed unless they ran.
- Test commands reviewers should quote: `python3 scripts/harness-gates/gate_test.py`; `python3 scripts/harness-gates/commit_gate_test.py`; for broader harness work `python3 scripts/qas/run_suites.py` (or `--only` the touched suites).

## Lessons (dated, one line each)
- (none yet)
