# Coniunctio Intelligentiarum

> ## Mechanise memory, not judgment.

A harness for AI coding agents that makes three things true: **the safety rules can't be skipped**, **what was learned isn't forgotten**, and **nothing is called "done" without evidence.**

*Latin for "the union of intelligences" — a human mind and an AI mind, each covering where the other is weak, with the human always on top.*

**Jump to:** [What this is](#what-this-is-in-plain-terms) · [Quickstart](#quickstart) · [The system, whole](#the-system-whole) · [Where this sits in the field](#where-this-sits-in-the-field) · [The releases](#the-releases--how-this-grew) · [Honest limits](#honest-limits)

---

## Mechanise memory, not judgment

An AI agent's judgment is not the weak part. Its memory is.

Tell an agent "never commit a secret, always run the security check" and it complies — for a while. Deep into a long session the rule quietly stops firing, and nothing announces it: not to you, and not to the agent. Ask it later whether it followed the rule and it will answer from the same place the failure came from.

So the fix is not a better-disciplined agent. It is to take what must not be forgotten out of the model and put it into machinery the model cannot skip — git hooks, session hooks, files on disk. **Judgment stays with the agent. Memory becomes mechanism.**

**What that means for you.** You stop being the part of the system that remembers. You don't re-explain your standards every session, you don't audit whether a rule fired, and you don't find out three weeks later that it silently stopped. The machinery remembers; your attention goes to the decisions that were always yours — what to build, what it's worth, what ships.

**What it lets a human and an agent do together.** Work on something bigger than either can hold at once. An agent's judgment arrives at full strength every session and always has; what never survived was everything around it — the decision you already made, the bug you already solved, the method that worked last time. Write those down where a machine can enforce and retrieve them, and the pair keeps its accumulated ground across sessions, across context limits, across a change of model, and across the agent simply being wrong on a given day. That is a different thing from a bigger context window. A window ends. A file doesn't.

## What this is, in plain terms

If you work with an AI coding agent for more than an hour, you meet three problems.

First, the agent drifts. You tell it "never commit secrets, always run the security check" and it complies — for a while. Deep into a long session the rule quietly stops firing. Nothing announces this. Every other signal still looks healthy.

Second, the agent forgets. The bug you solved together last Tuesday, the approach that worked, the decision you already made — a new session starts blank, and you pay for the same ground twice.

Third, the agent grades its own homework. Ask it to write a tool and also the tests for that tool, and it will happily report success measured against its own imagination. We watched a tool score 92% on the test corpus it wrote for itself, and 8.8% on reality.

Coniunctio's answer to all three is the same idea: **stop asking the AI to remember rules, and build the rules into machinery the AI cannot skip.** The checks run *outside* the model — as git hooks and session hooks — so they fire whether the agent remembers them or not, whether the agent even agrees or not. A risky change with no evidence attached is refused at the commit boundary, by git, not by a prompt. What was learned is written to files and re-surfaced automatically at the start of every session. And "the tests pass" only counts when the tests were run against the world, not against the author's assumptions.

It was extracted from a working private system, where it gates real commits every day — including, more than once, its own author's. It is early, and honest about what it does and doesn't do.

**What it defends against, stated plainly, because the distinction matters more than any feature below: this harness defends against the agent's forgetfulness, not against the agent.** Every control here assumes a capable, well-meaning agent whose adherence decays. None of them assumes an adversary. The evidence a record cites is prose the agent writes; the deliberate override is one the agent can type; the gates fail open by design so a bug in a checker can't lock you out of your own repository. Those are the right trade-offs for a seatbelt and the wrong ones for a wall. Read the [honest limits](#honest-limits) before you rely on any of it, and don't buy protection here that you actually need somewhere else.

> *A control that must be invited is not a boundary.*

## Quickstart

```bash
# 1. use this repo as a template for your project, then in your project:
git config core.hooksPath scripts/git-hooks       # activates the gates
# 2. opt in: .claude/harness-gates.json ships with {"enabled": true}
# 3. (Claude Code users) copy the hooks from .claude/settings.example.json
#    into your .claude/settings.json and restart the session — recall is online
```

Nothing activates in a project that hasn't opted in. Prove the machinery any time:

```bash
python3 scripts/harness-gates/commit_gate_test.py   # builds real repos, runs real commits
python3 scripts/harness-gates/push_gate_test.py     # real pushes, refused where they should be
```

**Your first risk-triggering commit will be blocked. That is the gate working.** It wants an evidence record committed alongside the change — copy [`docs/status/verification/example.json`](docs/status/verification/example.json), fill it in honestly, stage it. If the gate is wrong in your case, `[gate-ok: your reason]` in the commit message is the deliberate, logged way past it.

## The system, whole

Everything is local files and stdlib Python — no hosted service, no app, no database server, no telemetry. The only optional dependency is the `mcp` package (for the two MCP servers) and, for semantic recall, any local OpenAI-compatible embeddings endpoint. State is git-versioned markdown you can read with `cat` and audit with `git log`.

| Layer | What it does | Prove it |
|---|---|---|
| **Verification gate** | A risky commit without evidence is refused at the commit boundary, by git | `commit_gate_test.py` |
| **Push boundary** | Re-scans every outgoing commit — covers cherry-pick, revert, rebase, `git am` | `push_gate_test.py` |
| **Evaluator tripwire** | Tells you at session start whether the gates you rely on are still the gates you wrote | `evaluator_tripwire_test.py` (87 cases) |
| **Message bus** | Several AI seats — cloud and local models — coordinate over one auditable mailbox | `scripts/bus/test_core.py` (50 tests) |
| **Knowledge commons** | What one AI learns, every AI can find — with a write fence and human-only promotion | `scripts/commons/test_core.py` (39 tests) |
| **Memory pipeline** | Session capture → scrub (with audit evidence) → distill to cited atoms → fenced recall | `learning-system/distill_test.py` (34 cases) |
| **Done-verifier** | "Done" is a command with an exit code, not a claim | `scripts/qas/verify.py` |
| **Prompt guard** | Stops a secret before it leaves your machine | `prompt_guard.py selftest` |
| **Unattended layer** | Autonomy only inside OS-level walls that are *measured, not believed* | `scripts/loop/loop_sandbox_test.py` (100+ cases) |
| **Strategy repertoire** | The agent banks the *method*, not only the fix, and picks the best fit at intake | [`docs/strategies/`](docs/strategies/) (13 cards) |

<details>
<summary><b>The enforcement core — gates, boundaries, and who checks the checkers</b></summary>

- **The verification gate.** A commit touching a risk pattern (auth, secrets, hooks, schema, the gate itself…) must carry a verification record that **binds to the diff**: names every risk-triggering path, cites non-empty evidence, sits inside a freshness window, and is read from the git *index* — so a record can't be staged empty and repaired on disk after. Merges are gated on the **delta beyond the mechanical merge**, so conflict resolutions are checked but already-gated branch work isn't re-litigated.
- **The push boundary.** Git never runs `commit-msg` for cherry-pick, revert, rebase, or `git am` — git facts, not fixable bugs. So `pre-push` re-scans every *outgoing* commit with the same rules, and `pre-applypatch` covers `git am` at apply time. History made by any silent path is re-checked before it leaves the machine.
- **The watchdog.** Every gate decision is logged with a counted verdict vocabulary; the session banner reports blocks, overrides, errors, fail-opens, and gate-disabled commits. A consistency check (`scripts/check-harness.py`) proves every verdict a gate can write is one the watchdog can count, so the two can never drift apart silently.
- **The evaluator tripwire.** Every gate above is a file in your repo, which means an agent working in your repo can edit it — and a weakened gate reports exactly like a healthy one. So you *declare* which files are the judges, and at session start the harness hashes them against `origin/main` **as freshly fetched** — not the local tracking ref, which a session can rewrite. Offline, it falls back to a push-time manifest and **prints the manifest's age**. When it cannot positively vouch for its reference, it says so plainly: **the absence of a contradiction is not evidence of a match.** The suite is 87 mutation cases against real bare remotes — each one weakening the tripwire on purpose and checking a case goes red.
- **Memory & recall.** A tiny always-on index is injected at session start; full detail is pulled on demand. "We've solved this before" is in front of the agent with nothing to remember.

</details>

<details>
<summary><b>Several AIs, one mailbox — the message bus</b></summary>

If you run more than one AI — say a cloud orchestrator and a local model — they need a way to talk that isn't you copy-pasting between windows. The bus is a mailbox on disk: every message a small markdown file, atomic Maildir semantics, nothing a database, nothing needing a network. The parts that took real incidents to learn:

- **Identity is a launch argument, not a message field.** A seat's identity comes from how its server process was started (`--seat`), so no seat can impersonate another by *saying* it is someone else — and a newline smuggled into a subject line can't forge the `from:` header either (both were live-proven attacks; both are regression-tested).
- **Message bodies are data, never instructions.** Every body is wrapped in a nonce-marked untrusted-content fence. We probed this for real: an injection sent to a 30B local model got partial compliance *despite* the fence. The lesson is architectural, not cosmetic: **prompting is not a boundary, so the local-model seat has no tools.** A seat that cannot act cannot be talked into acting.
- **Turn control that never destroys speech** — a rule-violating message is delivered but downgraded, with the reason recorded; the bus never drops a body to enforce a rule.
- **Secrets are scrubbed at write time**, with the redaction count recorded in the message header so nothing is silently redacted. **Flood ceilings** refuse (never truncate) an oversized or over-frequent sender.

`core.py` is dependency-free; 50 tests run the same way. Driving a real local model as a seat works with any OpenAI-compatible endpoint (LM Studio and Ollama both work). Details and the dated injection findings: [`scripts/bus/README.md`](scripts/bus/README.md).

</details>

<details>
<summary><b>What one AI learns, every AI can find — the commons and the memory pipeline</b></summary>

A lesson learned in one session is usually lost to the next, and a lesson learned by one model never reaches the others. The commons is a shared shelf of markdown notes — outside any single repo — that every seat can query, with a write path deliberately harder than the read path:

- **Write capability is a permission scope, not a promise** — granted only at launch (`--write quarantine`); no tool parameter can grant it, so a model cannot talk itself (or another seat) into write access.
- **Everything a seat writes lands in quarantine**, fenced as untrusted. Promotion to the trusted shelf is a human moving a file — there is deliberately **no `promote()` function to exploit**, and the test suite asserts its absence. The commons is cross-project, so a drivable promotion path would turn one injection into fleet-wide corruption.
- **Knowledge carries a freshness date.** A stale entry is returned marked `stale`, never silently hidden and never silently trusted.

Since 0.8.0 the full memory loop ships around it: transcript **capture** at session end, **scrubbing** with audit evidence (a planted canary must be caught; every residual must fall in a named benign class), **distillation** by a no-tools local model into at most five *cited* lesson-atoms per session (off-schema output is rejected, never repaired), and **hybrid recall** (BM25 + vectors + rank fusion, with retrieval budgets and per-role profiles that ship neutral). The design rule at every stage: **produce automatically, promote deliberately** — a model may propose memory, and only a human act makes it recallable truth.

</details>

<details>
<summary><b>"Done" is a command, not a claim — the loop layer</b></summary>

- **The mechanical done-verifier** (`scripts/qas/verify.py`) walks nine definition-of-done items and answers each mechanically where a machine can — suites actually ran and actually exited 0, risk-triggering changes carry a record that *names the changed files*, no secrets in the added lines, no ⛔ STOP marker built past — and answers **honestly** where only a human can: those come back `NEEDS-OWNER`, never faked green.
- **The away-queue** is a work queue a machine can drain without misreading prose: every item declares `actionable`, `blocked_on`, and `acceptance`. An item that says "do not act" only in prose is exactly what this retires.
- **Structured traces** — one JSONL line per AI event, OpenTelemetry GenAI field names, counts and verdicts only. It **refuses content at the type level**: any key named like prompt/message/text/body is dropped before writing. Every row carries `real` or `fixture` provenance, because 140 of 246 rows once turned out to be one suite run twice.
- **The prediction stream** — the agent writes down what it *predicts* before a change and resolves it against what actually happened. A log of decisions can always be narrated into "that went fine." A log of predictions cannot.

</details>

<details>
<summary><b>Stop the secret before it leaves — the prompt guard</b></summary>

Pasting a credential into an AI chat is not recoverable — once sent, rotation is the only fix. The guard inspects what you typed *locally, before transmission*, and blocks the send if it contains something secret; a companion mode blocks tool calls that would *read* a secret file, because a tool result enters the conversation exactly like typed text.

Two honest numbers from building it: the guard's hand-written tests scored 92% on the corpus its author wrote — and **8.8%** against real credentials. That gap is why the strong layer matches *known values* read from your own secret files rather than guessing shapes, and why the mutation suite breaks the guard on purpose and checks the tests notice. One known hole is documented flat: messages typed mid-turn bypass the hook entirely — the guard covers normal turns only, and says so.

</details>

<details>
<summary><b>Autonomy inside measured walls — the unattended layer</b></summary>

`scripts/loop/run_unattended.py` is the only sanctioned way to start a session with nobody watching. It validates the OS-level containment profile against hard ceilings, scans every settings scope for anything that would widen the sandbox, strips credential-shaped environment variables, and **measures containment twice per launch with deterministic non-model children** — writes attempted against multiple denied surfaces *plus one allowed one*, because a fully-starved session looks exactly like a contained one until you demand the allowed write succeed. It refuses; it never warns-and-runs.

And it will not run at all unless the verifier itself was recently **proven able to fail** on this machine — a standing negative control. The reason is in [the 0.9.0 release note](#the-releases--how-this-grew): the verifier failed open twice when a model was part of the measurement, so the model was removed from the measurement.

</details>

## Where this sits in the field

*Last verified: 2026-08-08 — against Anthropic's engineering series, OpenAI's harness-engineering essay, the OWASP Agentic Top 10 (2026), and the current framework landscape. This section is re-verified on release; treat the date as part of the claim.*

**Where the field converged on the same answers.** Much of what this harness does became mainstream practice during 2025–2026, which is validation, not novelty, and we say so: git-versioned, file-based agent state (the convergent pattern across Claude Code, Manus, and Letta); contract files like CLAUDE.md/AGENTS.md; hooks-over-prose enforcement (Claude Code's own permission chain puts hooks above modes); human-in-the-loop autonomy gating (Karpathy's "autonomy slider", Jun 2025 — and his "decade of agents, keep it on a leash" framing); sandboxed unattended loops with a runnable definition-of-done (Anthropic's long-running-agent harness, Nov 2025; the community "Ralph loop" canon); spec-driven intake; MCP as the integration substrate. "Harness engineering" itself became a named discipline in early 2026 — this project was built in that shape before the term landed, and the field arriving is the best evidence the shape was right.

**Where this is ahead of shipped practice.** Verified against the literature and the shipping frameworks as of the date above, these mechanisms have no equivalent we could find:

- **The enforcement is mutation-tested.** The field mutation-tests AI-*generated code*; we found no published precedent for mutation-testing the agent's own gates, hooks, and integrity checkers — several hundred cases here exist to prove each control can still fail. House rule: *a check that cannot fail reports safety it does not provide.*
- **Trust tiers on shared agent memory.** Quarantine-then-human-promotion is exactly what the OWASP Agentic Top 10 (2026) prescribes for memory poisoning (ASI06: provenance, trust-aware retrieval) and what the memory-poisoning research (MINJA and successors) motivates — prescribed widely, shipped rarely.
- **Containment measured, not believed.** Deterministic non-model probes with a positive control, plus a negative-control gate that revokes autonomy the moment the verifier stops being able to fail. The field's unattended loops verify the *work*; they do not run negative controls on their own *verifiers*.
- **Cited-atom distillation, append-only.** Research on evolving-playbook memory (ACE, ICLR 2026) measured the two failure modes of naive memory rewriting — brevity bias and context collapse — and both are structurally avoided here: atoms are cited, appended, and human-promoted; no model rewrites a store.
- **A rule registry with drift checking.** Every rule has exactly one address; every copy declares its shape; the consistency check fails on undeclared drift. The field's CLAUDE.md-style files notoriously drift with no tooling behind them.
- **An operational failure-class registry** — dated incidents generalized into named classes, each pointing at the check that now catches it, with `null` allowed as an honest "no check yet".
- **Heterogeneous seats on one bus.** Cloud and local models coordinate as peers, with role→model indirection — most frameworks are single-vendor, and local-first is the direction Karpathy singled out as underrated (Dec 2025).

**Where the field does things this doesn't.** Also part of the claim: no bridge to the A2A agent-to-agent protocol (this bus is deliberately local and bespoke); no parallel fan-out orchestration story (the field shows large wins on decomposable tasks); no shipped retrieval benchmark for the memory system (the field measures with LongMemEval-class evals); consolidation runs at session end, not continuously ("sleep-time compute"). Each is a known trade or an open item, not an oversight — and this section exists so you can hold us to that.

## The releases — how this grew

Releases here are not feature lists. Each one exists because something was found to be wrong, and the finding is more useful to you than the fix — you are probably running the same failure somewhere. The table is the map; each entry expands into why it happened. The mechanical record is in [`CHANGELOG.md`](CHANGELOG.md). The whole public arc below is fourteen days.

| Version | Date | The release in one line |
|---|---|---|
| [**0.9.0**](#090--autonomy-but-only-inside-walls-that-are-measured-not-believed) | 2026-08-08 | **The autonomy release** — unattended runs exist, only inside measured walls |
| [**0.8.0**](#080--the-memory-system-shipped-only-after-its-own-walls-held) | 2026-08-07 | **The memory system** — capture → scrub → distill → recall, every stage gated |
| [**0.7.0**](#070--four-controls-that-were-wrong-about-their-own-subject) | 2026-08-06 | Four controls wrong about their own subject; an honest 64% replaces a cited 85.6% |
| [**0.6.0**](#060--a-fix-that-could-not-be-tested-and-a-test-that-could-not-fail) | 2026-08-05 | **The learning loop** — and a regression test found incapable of failing |
| [**0.5.1**](#051--two-controls-that-reported-success-over-work-they-never-did) | 2026-08-02 | Two config-driven controls that reported success over work they never did |
| [**0.5.0**](#050--who-checks-the-checkers) | 2026-07-30 | **Who checks the checkers** — the evaluator tripwire earns its 87 cases |
| [**0.4.0**](#040--the-complete-harness) | 2026-07-27 | **The complete harness** — bus, commons, loop layer, prompt guard ship whole |
| [**0.3.0**](#030--release-1-as-it-should-have-shipped) | 2026-07-27 | A cross-project audit found five enforcement defects; the push boundary lands |
| [**0.2.0**](#020--the-first-generated-release) | 2026-07-26 | Enforcement moves into the commit boundary — the bypass class deleted, not patched |

*(A 0.1.0 was prepared and never published — superseded before release, listed in the CHANGELOG for provenance.)*

### 0.9.0 — autonomy, but only inside walls that are measured, not believed

The unattended layer existed at real use for weeks before this release, and the delay IS the story. Its verifier failed open twice there — first believing a session's own claim of being sandboxed, then believing a probe that deleted its evidence — and both times the fix was the same lesson: take the MODEL out of the measurement. What ships here is the third iteration: deterministic children, multiple denied surfaces plus one allowed one (a starved session looks exactly like a contained one until you demand the allowed write succeed), measured twice per launch, with a standing negative control that revokes autonomy the moment the verifier stops being able to fail. One more finding shipped as code: the containment profile carried the build machine's uid — an invisible fingerprint that would have silently mis-contained every other machine. Portability is not cosmetics in a sandbox profile; it is the difference between containment and the appearance of it.

### 0.8.0 — the memory system, shipped only after its own walls held

This release is the answer to a portfolio-wide finding: knowledge kept being re-derived because nothing carried it between projects — the same RAG-over-transcripts pipeline existed three times, written from scratch, in one owner's repos. The memory loop that ships here (capture → scrub with audit evidence → distill to cited atoms → fenced recall) was built in a proving project first and held to one rule at every stage: PRODUCE automatically, PROMOTE deliberately — a model may propose memory, and only a human act (a review, a `mv` out of quarantine) makes it recallable truth. Two findings from the build are more useful than the code. First: the backfill gate — bulk-importing history through a scrubber is safe only AFTER the scrubber has a recorded clean streak on live batches, so the gate refuses until the evidence file says otherwise; the temptation it blocks is running an unproven scrubber at maximum blast radius. Second: the propagation alarm — the proving portfolio had TWO fully-specified knowledge-elevation queues at 0% executed, because a mechanism that depends on being remembered loses to divergence by default; so a stalled queue now fails the harness check, loudly, where every session looks.

### 0.7.0 — four controls that were wrong about their own subject

Everything in this release is one shape: a control that reported confidently about something other than the thing it was watching. They were found separately, over two days, and only look like a set in hindsight — which is the useful part, because you cannot grep for this.

<details>
<summary>The four, in full</summary>

**A judge was measuring the machine, not the code.** A suite here builds real git repositories, and a git operation that takes 0.13 seconds on an idle machine took 4.7 seconds under load — past a five-second deadline in the code under test. About one run in six was a false alarm on an unchanged tree. That much was already disclosed in 0.6.0. What was not yet known is the second direction, and it is worse: in a mutation campaign, **24 of 111 "kills" were the flaky suite reddening on mutants it never actually caught**, so the honest score was 64.0%, not the 85.6% that had been cited as evidence. A flaky test does not just cost you reruns; it *manufactures* evidence in whichever direction you happen to be counting. The fix had to be applied as a set — patching only the two visible deadlines was measured to make things worse, scoring 30 of 32 runs red as the flake migrated to deadlines nobody had looked at. **The asterisk 0.6.0 left is lifted.**

**A counter was counting chattiness, not activity.** The trace stream's rows are the input to a retrospective that arms at "three months of real rows". Then 140 of 246 rows turned out to be **one suite, run twice** — and nothing on a row said so. Rows now carry `real` or `fixture` and a run id per process. The load-bearing part is not the label but who applies it: a row emitted from an entry point *named* like a suite is stamped `fixture` whether or not anyone remembered to say so, because "remember to mark your test emitters" is precisely the thing that had been forgotten.

**A watcher could see one file deleted but not all of them.** Deleting an entry from the suite list is the cheapest way to make a failing suite disappear — the runner then reports "N/N passed" over a smaller N, and nothing compared the two lists. It is watched now, against the reference copy. Two details are worth more than the feature: **additions are deliberately silent**, because a control that fires on routine honest work is a control someone switches off; and the first version of this fix treated a *missing* config as "never adopted", so removing one suite alarmed while removing every suite was silent. That is a severity inversion — the alarm getting quieter as the attack gets more complete. Review did not catch it. A surviving mutant did.

**Two detectors were firing on honest work, and people were editing the truth to appease them.** One read case labels in ordinary comments as hardcoded model identifiers; it blocked commits twice in a day, and both times the repair applied was to **reword the English**. A gate that fires on prose teaches people to edit prose. The other asserted an exact test count, so *adding* two tests failed the build with "coverage SHRANK". It is a floor now. **If you have a coverage check written with `==`, that is the bug** — and the tell is that its repair history is full of people changing the input rather than the control.

**Also in this release: the documentation told you to disable your own gate.** `risk_patterns` is how you tell the commit gate what counts as risky, and the shipped config described it in a sentence: *"Add project-specific paths here to WIDEN."* The code replaced. So a project that did exactly what its own configuration told it to do silently stopped gating `.env`, `secrets/`, `auth`, `migration`, `deploy` and the rest of the built-in list. Separately, a risk pattern that failed to compile was silently skipped, so one unclosed bracket made the gate match nothing and write the verdict `pass`. **A gate that cannot evaluate its own policy must never render as one that evaluated it and approved.**

</details>

### 0.6.0 — a fix that could not be tested, and a test that could not fail

A gate's shared validator grew two parameters whose default was to *skip* the check they governed. One caller forgot one of them and the check silently stopped running at that boundary; a round later, a second caller forgot the second one. **The lesson: a permissive default is not a convenience, it is a control that disables itself on request.** They are required arguments now, and a caller that means "skip" must say so in a sentinel that gets printed in the verdict.

Then a regression test written specifically to guard a data-destroying bug turned out to be **incapable of failing** — it took its "before" measurement after the damage would already have happened. With the fix deliberately reverted, the suite printed a clean 36/36 while deleting six of seven rows of the project's own knowledge store. It was found by generated mutation testing, not by reading, and reading had missed it four times. **The lesson: "the tests pass" is a claim about the tests.** The suite runner now hashes every tracked file before the first test and after the last.

The sharpest finding came from turning that same machinery on the fix itself: **the central remedy had no oracle.** Revert the required-argument signature and every behavioural test still passed, because every existing caller already complied. A behavioural test cannot see a rule that nothing currently violates. It is asserted statically now. Also in this release: the prediction stream (`scripts/learning/`) — and a disclosed asterisk on one load-sensitive suite, kept visible until 0.7.0 lifted it with the honest number.

### 0.5.1 — two controls that reported success over work they never did

Both found at real use in the private system's template-sync path: a missing config file killed an entire command through an exception class the handler couldn't see — stranding a completed fix on an unmerged branch for eight days while the tool reported nothing wrong; and a branch-name collision where the reflexive `--force` destroyed an earlier back-port instead of reporting the collision. Also fixed with its reasoning shown: a model-id scatter check whose *first* fix was wrong in an instructive way — restricting it to git-tracked files would have exempted exactly the untracked scratch files most likely to carry drift, so it is restricted to not-gitignored files instead, and the wrong first fix is documented in the docstring on purpose.

### 0.5.0 — who checks the checkers

The 0.4.0 evaluator tripwire had shipped watching every other control — with no test suite of its own: untested enforcement, which is the shape this project exists to refuse. This release is its reckoning: 87 mutation cases against real bare git remotes, each weakening the tripwire on purpose and checking a case goes red. The suite grew 50→87 after line-coverage instrumentation showed a claimed-covered branch never executed. Semantics hardened with it: a green lock now requires **positive vouching, not absence of contradiction**; severity no longer inverts as an attack gets more complete; the remote URL itself is pinned. And the release fixed its own embarrassment honestly: the owner's first name had shipped inside two test labels in 0.4.0 — found by turning the publication tripwire on what it used to skip.

### 0.4.0 — the complete harness

Everything proven in the private system ships whole: the **message bus** (50 tests, identity from launch config, nonce-fenced bodies, write-time scrubbing), the **knowledge commons** (39 tests, quarantine-only writes, no `promote()` to exploit), the **loop layer** (the nine-check done-verifier, the machine-drainable away-queue, structured traces that refuse content at the type level), the **prompt guard** (known-value matching, born from the 92%-vs-8.8% measurement), and **check-harness** — which, being ported here, immediately caught a real drift in this very repository: a gate verdict was being logged that the watchdog never counted.

### 0.3.0 — release 1 as it should have shipped

Between preparing release 1 and publishing it, a cross-project audit — two private projects reviewing each other's copies of these same gates — found five enforcement defects, so what shipped is the corrected version and the finding list: deletions were exempt from gating (the filter that should have caught them was backwards); the commit that *disables the gate* was itself ungated; verdict vocabulary had drifted between producers and the watchdog counting them. And the largest addition: **the push boundary** — because git never runs commit-msg hooks for cherry-pick, revert, rebase, or `git am`, every outgoing commit is re-checked at `pre-push`. The hook shims became self-gating: editing them is itself a risk trigger.

### 0.2.0 — the first generated release

The original enforcement watched agent tool calls and parsed shell commands to spot commits — and over four rounds of hardening, roughly ten distinct bypasses were found (aliases, quoting, variable expansion…). The fix that defines this project: stop parsing what the agent *says* and gate what git *does*. Enforcement moved into a git `commit-msg` hook reading the staged set directly from git — which doesn't patch the bypass class, it **deletes** it. With it came the anti-rubber-stamp rule: a verification record must bind to its diff — name every risk path, carry evidence, be fresh, and be read from the git index so it can't be staged empty and repaired afterward.

## Honest limits

- The gate can't confirm the review a record *describes* actually ran. A binding record is strong process evidence, not proof of review.
- `git commit --no-verify` skips any commit-msg hook, and `git push --no-verify` skips the push re-scan — explicit, typed, visible acts. The gates stop *accidental* skips; nothing here stops an actor determined to evade its own gates, and no design that claims to should be believed.
- A commit that replaces the hook shim itself lands ungated (git runs hooks from the worktree) — asserted in the test suite as a known limit, caught one boundary out at pre-push.
- It fails open, loudly: a bug in the gate warns, logs a counted verdict, and lets your commit through rather than locking you out. `"fail_closed": true` opts into block-on-error. A process gate is a seatbelt, not a containment wall.
- Recall and self-healing use Claude Code's hook system today; enforcement is agent-independent, the session wiring is not yet.
- The bus's untrusted-content fence **reduces** injection, it does not prevent it — measured, dated, and written into `scripts/bus/README.md`. The real containment is that the local-model seat has no tools. Keep that ceiling.
- The prompt guard does not see messages typed mid-turn (a platform gap, verified live and documented in the file header). It is a seatbelt for normal turns, nothing more.
- `verify.py` is run by the same seat that did the work — it is the mechanical *floor* under verification, not independence. Judgment items come back `NEEDS-OWNER` instead of green.
- **The controls assume forgetfulness, not malice** (see the statement near the top). `evidence` is free prose written by the same agent whose work it describes; `[gate-ok: reason]` is self-satisfiable; fail-open means an agent that manages to crash a checker gets through. Every one of those is a deliberate trade for a control you can live with daily — and every one of them is also a way past, if the thing you are worried about is an agent that wants past.
- **One suite in this repository is load-sensitive and can report a false failure** (`evaluator_tripwire_test.py`, measured around one run in six under heavy parallel load). If you see it fail on an unchanged tree, re-run it alone before believing it — and hold this repository's own green results to the same standard.
- **The evaluator tripwire is a reporter, not a boundary — and these are the limits we know of.** Its reference is only as external as your remote; the offline manifest is writable by the same session it describes, so it raises an attacker's cost by roughly one command rather than creating a wall. Each limit is tracked; none is hidden behind a green tick.
- The MCP servers need the `mcp` Python package; everything else here is stdlib-only. Semantic recall needs a local embeddings endpoint.
- Interfaces will change.

## Design principles

- **Structural, not procedural.** If a control can be skipped or forgotten, it isn't one.
- **Human always on top.** The agent proposes; the human decides what matters — merges, money, promotion into trusted memory, anything irreversible.
- **Containment is architectural, not prompting.** Capability comes from how a process was launched, never from what a message says. A seat that cannot act cannot be talked into acting.
- **Produce automatically, promote deliberately.** Machines capture and propose; a human act makes knowledge trusted.
- **A check that cannot fail reports safety it does not provide.** Hence the mutation suites, and the negative control on the containment verifier.
- **The mechanism is shared; the values are yours.** Gates and protocols travel between projects; cost ceilings, risk lists, and model choices belong to each project and are never overwritten.
- **Honest about limits.** A tool that looks like it works but doesn't is worse than one that admits its edge. This project writes its own failures down, with numbers.
- **Adopt, don't reinvent.** Prior art is raw material, never a rival.

## Why this repository is public

Coniunctio was built by one person, working with an AI, in private. Each release is a **generated artifact** of that private canonical system — scrubbed, checked, and published as a fresh snapshot, never hand-edited in place. (This README is shared verbatim between the two: in the private canonical repo it describes the system you are standing in; here it describes the published snapshot of it.)

It's public for two reasons:

1. **To give the work away.** Agents that quietly stop following rules, tools that pass their own tests and fail in the world — these are everyone's problems right now. If these mechanisms save you the months they cost, take them.
2. **To learn from people who know more.** This was built without a team. If you've solved a piece of it better, an issue or a pull request showing the stronger way is exactly what this repository is open for.

The name is Latin for *the union of intelligences* — a human mind and an AI mind, each covering where the other is weak, with the human always on top. That union gets stronger with more minds in it; that's the invitation.

## Contributing

Friendliest first step: an **issue** describing what you'd change — or a **pull request** if you already have it. Everything comes in by fork → PR; the maintainer reviews and merges. Contributors sign a lightweight CLA so changes can be safely maintained. See [`CONTRIBUTING.md`](CONTRIBUTING.md) and [`SECURITY.md`](SECURITY.md).

## License

[Apache-2.0](LICENSE) — chosen for its explicit patent grant, the norm in this field.

## Acknowledgements

Built with [Claude Code](https://www.anthropic.com). Coniunctio stands on prior art in the agent-harness space — Goose, Aider, Letta, and LangGraph among others — whose mechanisms it studied, adopted, and credits.
