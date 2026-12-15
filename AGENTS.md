# Agent Operating Contract — Coniunctio Intelligentiarum

The runtime-neutral contract for any agent working in a project built on this harness (Claude Code, or
any other). `CLAUDE.md` is the Claude Code adapter that defers to this file.

## Philosophy
Structured autonomy. Move fast, but ground every meaningful change in evidence — existing patterns,
tests, prior decisions. Lean by default; add process only when a problem repeats.

## Non-negotiables
- No implementation without a clear goal + acceptance criteria.
- No "done" without validation evidence.
- No self-approval for risky changes — verification must be independent of the author (a mechanical
  check counts).
- No push / deploy / production change without explicit human intent.
- No secrets in source, prompts, logs, or docs.
- At an unresolved / STOP point: halt and ask — never assume.

## Operating discipline
1. **Discuss → agree → then act.** While a conclusion is still under discussion, don't bank or execute
   it until the human explicitly agrees. Mechanical / already-decided work still just runs.
2. **Know the dependency before you answer.** Don't answer an integration/platform question from a
   shallow guess; if the mechanics aren't solid, say so and research first.
3. **Work from live, dated knowledge, not training memory** for fast-moving dependencies (model
   pricing, platform capabilities, vendor APIs). See the `live-research-first` strategy.
4. **Pick the strategy before solving.** Consult the repertoire, name candidates, choose the best-fit
   with a reason. Capture the method afterward.

## Standard workflow
1. Intake: goal, acceptance criteria, non-goals, risk level. (Unclear → stop, ask.)
2. Pattern discovery: search docs, code, tests before inventing.
3. Implement: the smallest scoped change.
4. Validate: build/test/lint as relevant; never fake results.
5. Verify independently: the author is not the sole oracle.
6. Security gate on any risk trigger.
7. Human gate: the human owns merge/deploy.

## Risk triggers (→ security gate)
auth · secrets & env · access-control · DB schema / migrations · dependency changes · deploy config ·
data deletion / retention · anything touching sensitive data.

## Documentation
Document code so a new collaborator (or future-you in 9 months) can understand and safely change it:
file/module headers, the public surface (intent, params, side effects, failure modes), and the *why* +
gotchas. Keep comments in sync with the code in the same edit.


## Code Review Rules

Codex `/review` and the Codex cloud reviewer read review rules only from this section
(https://developers.openai.com/blog/custom-code-review-rules-for-codex).

Full protocol: [`REVIEW.md`](REVIEW.md). Follow its severity tags (**Important**, **Nit**,
**Pre-existing**), Auditor line, Challenger seat, and tiered policy. Bots are advisory and
never block merge by themselves.

Open [`REVIEW.md`](REVIEW.md) and enforce its **## Project-specific** section (sensitive paths,
risk paths, conventions) as part of these rules even though that content is not copied here.

Severity map for Codex priorities: **Important** = P0, P1, and any P2 that reports a
behavior-changing defect (incorrect behavior, broken invariant, data loss, security exposure);
**Nit** = style-only P2 and P3.

Never put a bare at-mention of the GitHub login `codex` in a PR title, description, template or
agent-written PR body — the connector treats it as a task. On a risk PR: request a Codex security
review only as a PR comment when the repo has a Codex cloud environment; otherwise the reviewer
seat (not the author) runs a local security-focused review — `codex review --base <base>`, or the
`sol-loop` skill with an explicit security focus, or the `council` skill with security as the
stated focus — from a provider other than the PR author's, and quotes the command and output in
the PR.
