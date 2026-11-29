<h1 align="center">Coniunctio Intelligentiarum</h1>

<p align="center">A harness for AI coding agents: unskippable gates, structural memory, and a growing repertoire of how we solve.</p>

<p align="center">
  <a href="#1-the-project-in-brief"><strong>The project</strong></a> ·
  <a href="#2-current-state">Current state</a> ·
  <a href="#3-architecture">Architecture</a> ·
  <a href="#4-honest-posture">Honest posture</a> ·
  <a href="#5-repository-map">Repository map</a> ·
  <a href="#6-how-to-start">How to start</a> ·
  <a href="#7-documentation-index">Documentation</a> ·
  <a href="#8-tracking-and-decisions">Tracking</a> ·
  <a href="#9-project-rules">Rules</a>
</p>

<p align="center">
  <img src="./docs/readme/hero.svg" width="100%" alt="Coniunctio Intelligentiarum: a human and an AI agent share judgment on top. Below them, mechanised memory — git hooks, evidence records, strategy cards, and a knowledge vault — holds what must not be forgotten. The human stays on top." />
</p>

Coniunctio Intelligentiarum (Latin for *the union of intelligences*) is a harness that makes three
things true when you work with an AI coding agent: **the safety rules cannot be skipped**, **what
was learned is not forgotten**, and **nothing is called “done” without evidence.**

Humans design and maintain it. Agents accelerate the work. Judgment stays with the seats; memory
becomes mechanism — git hooks, session hooks, and files on disk that the model cannot opt out of.

## What the project aims for

- **Structural, not procedural.** If a control can be skipped or forgotten, it is not a control.
  Source: [`docs/design/enforcement-not-prose.md`](docs/design/enforcement-not-prose.md).
- **Human always on top.** The agent proposes; the human decides what merges, what becomes trusted
  memory, and anything irreversible. Source: [`AGENTS.md`](AGENTS.md).
- **Containment is architectural.** Capability comes from how a process was launched, never from
  what a message says. Source: [`scripts/loop/README.md`](scripts/loop/README.md).
- **Produce automatically, promote deliberately.** Machines capture and propose; a human act makes
  knowledge trusted. Source: [`docs/design/memory-and-recall.md`](docs/design/memory-and-recall.md).
- **A check that cannot fail reports safety it does not provide.** Hence mutation suites and
  negative controls. Source: [`CHANGELOG.md`](CHANGELOG.md) (0.5.0–0.9.0).
- **Honest about limits.** Edges are written down with numbers, not hidden behind a green tick.

## What this project does not do

It does not replace your judgment, police a malicious agent, or claim to be a containment wall.
It does not stop `git commit --no-verify` or `git push --no-verify`. It does not prove that the
review a verification record *describes* actually ran. It is a process seatbelt against
forgetfulness — the right trade for daily use, the wrong one for an adversary. Details:
[section 4](#4-honest-posture) and [`SECURITY.md`](SECURITY.md).

> [!IMPORTANT]
> **Status as of 29 November 2026.** The latest published release is **0.9.0** (8 August 2026) —
> the autonomy release: unattended runs only inside measured walls. This repository is the
> **public generated artifact** of a private canonical harness; the last push to `main` was
> 8 August 2026. This README was rewritten on 29 November 2026 to match the landing-page standard
> used in sibling projects; **no application code changed in that rewrite.** The field comparison
> in the previous README was last verified on **8 August 2026** and has **not** been re-verified
> for this refresh. Detail: [section 2](#2-current-state).

> [!WARNING]
> **Fail-open by design, and no secrets in the tree.** A bug in a gate warns, logs a counted
> verdict, and lets the commit through rather than locking you out (`"fail_closed": true` opts
> into block-on-error). Never commit secrets, credentials, or patient/clinical data. Read
> [`SECURITY.md`](SECURITY.md) and [section 9](#9-project-rules) before changing a file.

This README is the landing page for the repository. It says what the project is, where it stands,
how it is built, and where each subject’s canonical document lives. It is aimed at someone who
arrives cold. It replaces nothing: for every subject, it points at the document that decides.

## 1. The project in brief

### The vision

A human mind and an AI mind, each covering where the other is weak, with the human always on top.
The harness takes what must not be forgotten out of the model and puts it into machinery the model
cannot skip. Judgment stays with the agent; memory becomes mechanism.

### The problem

If you work with an AI coding agent for more than an hour, three failures show up:

| Failure | What it looks like |
|---|---|
| **Drift** | “Never commit a secret, always run the security check” holds — until deep in a long session the rule quietly stops firing. Nothing announces it. |
| **Amnesia** | The bug you solved last Tuesday, the approach that worked, the decision already made — a new session starts blank. |
| **Self-grading** | Ask the agent to write a tool and the tests for that tool; it reports success against its own imagination. One measured gap here: hand-written tests scored **92%** on the author’s corpus and **8.8%** against real credentials ([`scripts/prompt-guard/`](scripts/prompt-guard/)). |

Source for the framing: the previous README (commit `3415be1`, 8 August 2026) and
[`docs/design/why-tests-pass-but-tools-are-weak.md`](docs/design/why-tests-pass-but-tools-are-weak.md).

### The answer

Stop asking the AI to remember rules. Build the rules into hooks and files the AI cannot skip. A
risky change with no evidence attached is refused at the commit boundary, by git, not by a prompt.
What was learned is written to files and re-surfaced at session start. “The tests pass” only counts
when the tests ran against the world.

> *A control that must be invited is not a boundary.*

### Design principles

Source: the principles banked in this repository’s operating docs and the previous README.

1. **Structural, not procedural.**
2. **Human always on top.**
3. **Containment is architectural, not prompting.**
4. **Produce automatically, promote deliberately.**
5. **A check that cannot fail reports safety it does not provide.**
6. **The mechanism is shared; the values are yours.** Gates travel between projects; cost ceilings
   and model choices stay per-project.
7. **Adopt, don’t reinvent.** Prior art is raw material, never a rival.
8. **Honest about limits.**

## 2. Current state

> **Date of this status: 29 November 2026.** Mechanical truth for releases lives in
> [`CHANGELOG.md`](CHANGELOG.md) and git tags. If this table and the changelog disagree, the
> changelog and tags win, and this README must be corrected.

| Item | State on 29 November 2026 | Notes |
|---|---|---|
| Latest tag | **v0.9.0** | Autonomy release, 8 August 2026 |
| Public repo | Yes | [beausee/coniunctio-intelligentiarum](https://github.com/beausee/coniunctio-intelligentiarum) |
| License | Apache-2.0 | [`LICENSE`](LICENSE) |
| Last `main` push | 8 August 2026 | Commits `49e1264` (0.9.0) and `3415be1` (README expansion) |
| Field comparison | Verified **8 August 2026** | Not re-verified in this README refresh — treat that date as part of the claim |
| Application code in this PR | Unchanged | Docs / README / `docs/readme/` only |

### The release arc

Releases here are not feature lists. Each one exists because something was found to be wrong. The
mechanical record is [`CHANGELOG.md`](CHANGELOG.md). The public arc through 0.9.0 spans fourteen
days (26 July – 8 August 2026).

```mermaid
flowchart TB
    R2["0.2.0 · 26 Jul 2026<br/>Enforcement moves into commit-msg"]:::fait
    R3["0.3.0 · 27 Jul 2026<br/>Push boundary · five defects fixed"]:::fait
    R4["0.4.0 · 27 Jul 2026<br/>Bus · commons · loop · prompt guard"]:::fait
    R5["0.5.0 · 30 Jul 2026<br/>Evaluator tripwire · 87 cases"]:::fait
    R51["0.5.1 · 2 Aug 2026<br/>Controls that reported success over work never done"]:::fait
    R6["0.6.0 · 5 Aug 2026<br/>Learning loop · unfalsifiable test found"]:::fait
    R7["0.7.0 · 6 Aug 2026<br/>Four mis-aimed controls · honest 64%"]:::fait
    R8["0.8.0 · 7 Aug 2026<br/>Memory system: capture → scrub → distill → recall"]:::fait
    R9["0.9.0 · 8 Aug 2026<br/>Unattended only inside measured walls"]:::cours
    NEXT["Later releases<br/>from private canonical"]:::plustard

    R2 --> R3 --> R4 --> R5 --> R51 --> R6 --> R7 --> R8 --> R9 --> NEXT

    classDef fait fill:#d1fae5,stroke:#059669,color:#064e3b,stroke-width:1px
    classDef cours fill:#e0f2fe,stroke:#0284c7,color:#0c4a6e,stroke-width:2px
    classDef plustard fill:#f3f4f6,stroke:#9ca3af,color:#374151,stroke-width:1px
```

Colour: green = shipped and tagged; blue = current published tip; grey = not in this public tree yet.

### What exists vs what does not

| Exists in this public tree | Does not ship here (by design or still private) |
|---|---|
| Verification gate, push boundary, evaluator tripwire | The private canonical harness that generates releases |
| Message bus (`scripts/bus/`, 50 tests) | Live corpora / vault contents (notes live outside git) |
| Knowledge commons MCP surface (`scripts/commons/`) | A `promote()` tool (asserted absent on purpose) |
| Memory pipeline (`learning-system/`) | Founder dashboard (“Memoria”) — private |
| Done-verifier, away-queue, traces, prediction stream | A2A agent-to-agent protocol bridge |
| Prompt guard (known-value matching) | Mid-turn typed-message coverage (platform gap) |
| Unattended launcher with measured containment | Parallel fan-out orchestration story |
| Strategy repertoire (13 cards under `docs/strategies/`) | Continuous “sleep-time” consolidation |
| `failure-classes.example.json` | Adopted `docs/harness/failure-classes.json` (opt-in) |
| Operating contracts `AGENTS.md` / `CLAUDE.md` | Unpublished decision-log codes (`ADR …`, `FC-…` citations) |

## 3. Architecture

### Target shape

Everything is local files and stdlib Python — no hosted service, no app, no database server, no
telemetry. Optional: the `mcp` package (for the two MCP servers) and any local OpenAI-compatible
embeddings endpoint for semantic recall. State is git-versioned markdown you can read with `cat`
and audit with `git log`.

```mermaid
flowchart TB
    H["Human owner<br/>merge · promote · irreversible"]:::humain
    A["AI seats<br/>cloud and/or local"]:::agent

    subgraph ENF["Enforcement — outside the model"]
        CG["commit-msg gate<br/>scripts/harness-gates/commit_gate.py"]:::code
        PG["pre-push re-scan<br/>push_gate.py"]:::code
        SS["SessionStart<br/>session_gate.py · recall index"]:::code
        TW["Evaluator tripwire<br/>hashes judges vs origin/main"]:::code
    end

    subgraph MEM["Memory and coordination"]
        BUS["Message bus<br/>scripts/bus/"]:::code
        COM["Knowledge commons<br/>scripts/commons/"]:::code
        LS["learning-system/<br/>capture · scrub · distill · rag"]:::code
        STR["docs/strategies/<br/>method repertoire"]:::code
    end

    subgraph LOOP["Loop layer"]
        V["qas/verify.py<br/>done is a command"]:::code
        U["run_unattended.py<br/>refuse if walls fail"]:::code
        G["prompt-guard/<br/>block secrets before send"]:::code
    end

    H --> A
    A --> ENF
    A --> MEM
    A --> LOOP
    ENF --> MEM
    SS --> STR
    LS --> COM

    classDef humain fill:#fef3c7,stroke:#d97706,color:#78350f,stroke-width:2px
    classDef agent fill:#e0e7ff,stroke:#6366f1,color:#312e81,stroke-width:1px
    classDef code fill:#d1fae5,stroke:#059669,color:#064e3b,stroke-width:2px
    style ENF fill:#f0fdf4,stroke:#059669,color:#064e3b
    style MEM fill:#f8fafc,stroke:#94a3b8,color:#0f172a
    style LOOP fill:#ecfeff,stroke:#0891b2,color:#164e63
```

The diagram summarises what ships under `scripts/` and `learning-system/`. Canonical write-ups:
[`docs/design/enforcement-not-prose.md`](docs/design/enforcement-not-prose.md),
[`docs/design/memory-and-recall.md`](docs/design/memory-and-recall.md),
[`docs/harness/learning-loop-plan.md`](docs/harness/learning-loop-plan.md).

### Design rule

> **Judgment stays with the seats. Memory becomes mechanism.**

Enforcement runs in git hooks that read the staged set from git — they parse no agent command
strings. That deletes the command-obfuscation bypass class rather than patching it. Source:
[`docs/design/enforcement-not-prose.md`](docs/design/enforcement-not-prose.md).

### Tech stack

| Subject | Choice | Source |
|---|---|---|
| Language | Python 3, stdlib-first for hooks | [`scripts/harness-gates/README.md`](scripts/harness-gates/README.md) |
| Optional deps | `mcp` for bus/commons servers; OpenAI-compatible embeddings for semantic recall | [`learning-system/README.md`](learning-system/README.md) |
| Agent adapter | Claude Code hooks via `.claude/settings.example.json`; runtime-neutral contract in `AGENTS.md` | [`CLAUDE.md`](CLAUDE.md), [`AGENTS.md`](AGENTS.md) |
| State | Git-versioned markdown and JSON under `docs/status/` | This tree |
| Unattended containment | External `srt` profiles measured by `scripts/loop/` | [`scripts/loop/README.md`](scripts/loop/README.md) |
| License | Apache-2.0 | [`LICENSE`](LICENSE) |

### Learning loop (high level)

```mermaid
flowchart TB
    C["1 · Capture<br/>SessionEnd transcript"]:::agent
    S["2 · Scrub<br/>canary + residual audit"]:::code
    D["3 · Distill<br/>≤5 cited lesson-atoms<br/>status: candidate"]:::agent
    Q["4 · Quarantine<br/>fenced as untrusted"]:::code
    H{"5 · Human promotion"}:::humain
    T["6 · Trusted recall<br/>BM25 + vectors + fusion"]:::code

    C --> S --> D --> Q --> H
    H -->|"mv out of quarantine"| T
    H -->|"decline"| Q

    classDef agent fill:#e0e7ff,stroke:#6366f1,color:#312e81,stroke-width:1px
    classDef humain fill:#fef3c7,stroke:#d97706,color:#78350f,stroke-width:2px
    classDef code fill:#d1fae5,stroke:#059669,color:#064e3b,stroke-width:2px
```

Source: [`docs/harness/learning-loop-plan.md`](docs/harness/learning-loop-plan.md),
[`CHANGELOG.md`](CHANGELOG.md) § 0.8.0. Produce automatically; promote deliberately.

## 4. Honest posture

This section is the project’s hard constraints — the equivalent of a legal/independence protocol
in a product repo. Sources: [`SECURITY.md`](SECURITY.md), the previous README’s “Honest limits,”
and [`AGENTS.md`](AGENTS.md).

```mermaid
flowchart TB
    subgraph ASSUME["What the controls assume"]
        F["Capable, well-meaning agent<br/>whose adherence decays"]:::neutre
    end
    subgraph NOT["What they do not assume"]
        ADV["Adversarial agent<br/>trying to get past"]:::interdit
    end
    subgraph SEATBELT["Seatbelt behaviour"]
        FO["Fail open, loud<br/>ERROR verdict + allow"]:::code
        NV["--no-verify is typed and visible"]:::neutre
        EV["evidence is free prose<br/>binding ≠ proof of review"]:::neutre
    end

    F --> SEATBELT
    ADV -.->|"wrong tool"| SEATBELT

    classDef neutre fill:#f3f4f6,stroke:#9ca3af,color:#374151,stroke-width:1px
    classDef interdit fill:#fee2e2,stroke:#dc2626,color:#7f1d1d,stroke-width:2px,stroke-dasharray: 6 4
    classDef code fill:#d1fae5,stroke:#059669,color:#064e3b,stroke-width:2px
    style ASSUME fill:#f8fafc,stroke:#94a3b8,color:#0f172a
    style NOT fill:#fef2f2,stroke:#dc2626,color:#7f1d1d
    style SEATBELT fill:#f0fdf4,stroke:#059669,color:#064e3b
```

| Constraint | Meaning |
|---|---|
| Forgetfulness, not malice | Every control assumes decay of adherence, not an adversary |
| Fail-open default | Gate bugs warn and allow; `"fail_closed": true` is opt-in |
| Binding record ≠ proof of review | The record must name paths and carry evidence; it cannot confirm the review ran |
| Explicit escapes stay visible | `[gate-ok: …]` and `--no-verify` are logged / typed acts |
| No secrets in source | Not in code, prompts, logs, docs, or issues |
| Human owns irreversible acts | Merge, deploy, promotion into trusted memory |

## 5. Repository map

```mermaid
flowchart TB
    ROOT["coniunctio-intelligentiarum/"]:::neutre
    ROOT --> AG["AGENTS.md · CLAUDE.md<br/>operating contracts"]:::docs
    ROOT --> SCR["scripts/<br/>gates · bus · commons · loop · qas · …"]:::code
    ROOT --> LS["learning-system/<br/>scrub · distill · rag"]:::code
    ROOT --> DOC["docs/<br/>design · harness · strategies · status · readme"]:::docs
    ROOT --> CL[".claude/<br/>opt-in config · settings example"]:::neutre

    classDef neutre fill:#f3f4f6,stroke:#9ca3af,color:#374151,stroke-width:1px
    classDef code fill:#d1fae5,stroke:#059669,color:#064e3b,stroke-width:2px
    classDef docs fill:#e0f2fe,stroke:#0284c7,color:#0c4a6e,stroke-width:1px
```

| Path | What it holds | Read first |
|---|---|---|
| [`AGENTS.md`](AGENTS.md) | Runtime-neutral operating contract | This file, then `CLAUDE.md` if you use Claude Code |
| [`CLAUDE.md`](CLAUDE.md) | Claude Code adapter; defers to `AGENTS.md` | After `AGENTS.md` |
| [`scripts/harness-gates/`](scripts/harness-gates/) | Commit / push / session gates and their suites | [`scripts/harness-gates/README.md`](scripts/harness-gates/README.md) |
| [`scripts/git-hooks/`](scripts/git-hooks/) | Thin shims: `commit-msg`, `pre-push`, `pre-commit`, `pre-applypatch` | Wire via `core.hooksPath` |
| [`scripts/bus/`](scripts/bus/) | File-backed multi-seat message bus | [`scripts/bus/README.md`](scripts/bus/README.md) |
| [`scripts/commons/`](scripts/commons/) | Knowledge commons MCP surface | [`scripts/commons/README.md`](scripts/commons/README.md) |
| [`scripts/loop/`](scripts/loop/) | Unattended ⇒ sandboxed launchers | [`scripts/loop/README.md`](scripts/loop/README.md) |
| [`scripts/qas/`](scripts/qas/) | Mechanical done-verifier | `verify.py` header |
| [`scripts/prompt-guard/`](scripts/prompt-guard/) | Local pre-send secret blocking | `prompt_guard.py selftest` |
| [`scripts/learning/`](scripts/learning/) | Prediction stream / learning harvest | `loop.py` |
| [`scripts/trace/`](scripts/trace/) | Content-refusing structured traces | `trace.py` |
| [`scripts/check-harness.py`](scripts/check-harness.py) | Consistency check across gates and watchdogs | Run after gate edits |
| [`learning-system/`](learning-system/) | Scrub, distill, RAG | [`learning-system/README.md`](learning-system/README.md) |
| [`docs/design/`](docs/design/) | Why the mechanisms look like this | [`enforcement-not-prose.md`](docs/design/enforcement-not-prose.md) |
| [`docs/harness/`](docs/harness/) | Verdict vocabulary, learning-loop plan, examples | [`verdict-vocabulary.md`](docs/harness/verdict-vocabulary.md) |
| [`docs/strategies/`](docs/strategies/) | 13 strategy cards + index | [`docs/strategies/README.md`](docs/strategies/README.md) |
| [`docs/status/`](docs/status/) | Verification record example, away-queue example | [`verification/example.json`](docs/status/verification/example.json) |
| [`docs/readme/`](docs/readme/) | Landing-page assets (this hero) | `hero.svg` |
| [`.claude/`](.claude/) | Opt-in `harness-gates.json`, settings example, commands | [`settings.example.json`](.claude/settings.example.json) |

## 6. How to start

### Prerequisites

- `python3` (stdlib is enough for the gates; this environment has 3.12)
- A git checkout of this repository (or a project that uses it as a template)
- Optional: Claude Code, for session hooks and recall injection
- Optional: `mcp` Python package, for the bus and commons MCP servers
- Optional: a local OpenAI-compatible `/v1/embeddings` endpoint, for semantic recall
- Optional: `srt` on `PATH`, only if you run the unattended layer

### Activate the gates in a project

```bash
# 1. Use this repo as a template (or copy the harness paths into yours), then:
git config core.hooksPath scripts/git-hooks

# 2. Opt in — this tree ships with the gate on:
#    .claude/harness-gates.json → {"enabled": true, "verification_dir": "docs/status/verification"}

# 3. Claude Code users: copy the hooks from .claude/settings.example.json
#    into .claude/settings.json and restart the session — recall is online
```

Nothing activates in a project that has not opted in (`enabled: true` in
`.claude/harness-gates.json`). The session gate can also self-heal `core.hooksPath` on a fresh
clone when Claude Code SessionStart hooks are registered.

### Prove the machinery

```bash
python3 scripts/harness-gates/commit_gate_test.py   # real throwaway repos, real commits
python3 scripts/harness-gates/push_gate_test.py     # real pushes, refused where they should be
python3 scripts/prompt-guard/prompt_guard.py selftest
python3 scripts/bus/test_core.py                    # 50 tests
python3 scripts/commons/test_core.py                # 39 tests
python3 learning-system/distill_test.py             # 34 cases
```

```mermaid
flowchart TB
    A["Clone or template the repo"]:::neutre
    B["git config core.hooksPath scripts/git-hooks"]:::code
    C["Confirm .claude/harness-gates.json<br/>enabled: true"]:::code
    D["Optional: copy settings.example.json hooks"]:::neutre
    E["Run commit_gate_test.py / push_gate_test.py"]:::code
    F["First risk-triggering commit<br/>needs a verification record"]:::humain

    A --> B --> C --> D --> E --> F

    classDef neutre fill:#f3f4f6,stroke:#9ca3af,color:#374151,stroke-width:1px
    classDef code fill:#d1fae5,stroke:#059669,color:#064e3b,stroke-width:2px
    classDef humain fill:#fef3c7,stroke:#d97706,color:#78350f,stroke-width:2px
```

**Your first risk-triggering commit will be blocked. That is the gate working.** Copy
[`docs/status/verification/example.json`](docs/status/verification/example.json), fill it in
honestly, and stage it with the change. If the gate is wrong for your case,
`[gate-ok: your reason]` in the commit message is the deliberate, logged escape hatch.

### Command cheatsheet

| Goal | Command |
|---|---|
| Wire git hooks | `git config core.hooksPath scripts/git-hooks` |
| Prove commit gate | `python3 scripts/harness-gates/commit_gate_test.py` |
| Prove push boundary | `python3 scripts/harness-gates/push_gate_test.py` |
| Consistency check | `python3 scripts/check-harness.py` |
| Prompt-guard self-test | `python3 scripts/prompt-guard/prompt_guard.py selftest` |
| Bus unit tests | `python3 scripts/bus/test_core.py` |
| Commons unit tests | `python3 scripts/commons/test_core.py` |
| Index / query notes | `python3 learning-system/rag.py index` · `… query "…"` |
| Done-verifier | `python3 scripts/qas/verify.py` |
| Unattended (only if walls hold) | `python3 scripts/loop/run_unattended.py` — refuses when measurement fails |

## 7. Documentation index

**Status as of 29 November 2026.** Each row links to the file that makes the claim true.

### Design and operating docs

| Document | Role |
|---|---|
| [`AGENTS.md`](AGENTS.md) | Runtime-neutral operating contract |
| [`CLAUDE.md`](CLAUDE.md) | Claude Code adapter |
| [`docs/design/enforcement-not-prose.md`](docs/design/enforcement-not-prose.md) | Why enforcement is a mechanism |
| [`docs/design/memory-and-recall.md`](docs/design/memory-and-recall.md) | Memory / recall design |
| [`docs/design/strategy-repertoire.md`](docs/design/strategy-repertoire.md) | Method layer |
| [`docs/design/vault-contract.md`](docs/design/vault-contract.md) | Vault folders, promotion gate |
| [`docs/design/why-tests-pass-but-tools-are-weak.md`](docs/design/why-tests-pass-but-tools-are-weak.md) | Self-grading failure mode |
| [`docs/harness/verdict-vocabulary.md`](docs/harness/verdict-vocabulary.md) | Counted gate verdicts |
| [`docs/harness/learning-loop-plan.md`](docs/harness/learning-loop-plan.md) | Capture → scrub → distill → recall |
| [`docs/harness/owner-communication-protocol.md`](docs/harness/owner-communication-protocol.md) | Owner-communication pattern |
| [`docs/harness/failure-classes.example.json`](docs/harness/failure-classes.example.json) | Opt-in failure-class registry shape |
| [`docs/strategies/README.md`](docs/strategies/README.md) | Strategy repertoire index (13 cards) |
| [`docs/research/platform-capabilities/os-sandboxing.md`](docs/research/platform-capabilities/os-sandboxing.md) | OS sandboxing notes |
| [`CONTRIBUTING.md`](CONTRIBUTING.md) | How contributions land (public vs canonical) |
| [`SECURITY.md`](SECURITY.md) | Reporting and honest security posture |
| [`CHANGELOG.md`](CHANGELOG.md) | Mechanical release record |
| [`CLA.md`](CLA.md) | Contributor License Agreement |

### Component READMEs

| Document | Role |
|---|---|
| [`scripts/harness-gates/README.md`](scripts/harness-gates/README.md) | Gates, records, adoption switches |
| [`scripts/bus/README.md`](scripts/bus/README.md) | Message bus |
| [`scripts/commons/README.md`](scripts/commons/README.md) | Knowledge commons |
| [`scripts/loop/README.md`](scripts/loop/README.md) | Unattended ⇒ sandboxed |
| [`learning-system/README.md`](learning-system/README.md) | Scrub / RAG plumbing |

## 8. Tracking and decisions

```mermaid
flowchart TB
    CL["CHANGELOG.md + git tags<br/>what shipped"]:::docs
    ST["docs/status/<br/>verification · away-queue examples"]:::docs
    FC["failure-classes.json<br/>opt-in when adopted"]:::neutre
    PR["Pull requests<br/>public contributions"]:::humain
    CAN["Private canonical harness<br/>generates public releases"]:::neutre

    CAN -->|"scrubbed snapshot"| CL
    PR -->|"maintainer review"| CL
    ST --> CL
    FC -.->|"if adopted"| ST

    classDef docs fill:#e0f2fe,stroke:#0284c7,color:#0c4a6e,stroke-width:1px
    classDef humain fill:#fef3c7,stroke:#d97706,color:#78350f,stroke-width:2px
    classDef neutre fill:#f3f4f6,stroke:#9ca3af,color:#374151,stroke-width:1px
```

| Decision / posture | Date | Tracking |
|---|---|---|
| Enforcement in `commit-msg`, not shell parsing | 2026-07-26 (0.2.0) | [`CHANGELOG.md`](CHANGELOG.md), [`docs/design/enforcement-not-prose.md`](docs/design/enforcement-not-prose.md) |
| Push boundary for silent git paths | 2026-07-27 (0.3.0) | [`CHANGELOG.md`](CHANGELOG.md) |
| No `promote()` on commons writes | ships in commons | [`scripts/commons/README.md`](scripts/commons/README.md) |
| Produce automatically, promote deliberately | 2026-08-07 (0.8.0) | [`docs/harness/learning-loop-plan.md`](docs/harness/learning-loop-plan.md) |
| Unattended ⇒ measured sandbox; model out of measurement | 2026-08-08 (0.9.0) | [`scripts/loop/README.md`](scripts/loop/README.md) |
| Public artifact vs private canonical | ongoing | [`CONTRIBUTING.md`](CONTRIBUTING.md) |
| README landing-page refresh (docs only) | 2026-11-29 | This file · `docs/readme/hero.svg` |

Internal citation codes (`ADR …`, `D13`, `FC-…`, security-review labels) appear in comments as
provenance. **Those private decision documents are not published**; the rules they cite are also
stated in full where they are enforced. See [`CONTRIBUTING.md`](CONTRIBUTING.md).

## 9. Project rules

Binding rules for anyone working in this tree. Sources: [`AGENTS.md`](AGENTS.md),
[`CONTRIBUTING.md`](CONTRIBUTING.md), [`SECURITY.md`](SECURITY.md).

1. **No implementation without a clear goal and acceptance criteria.**
2. **No “done” without validation evidence.** Never claim tests passed unless they ran.
3. **No self-approval for risky changes.** Verification must be independent of the author (a
   mechanical check counts).
4. **No push / deploy / production change without explicit human intent.**
5. **No secrets** in source, prompts, logs, docs, or issues.
6. **At an unresolved / STOP point: halt and ask** — never assume.
7. **Outside contributions:** fork → branch → pull request; sign the CLA; the maintainer reviews.
8. **Risk-triggering commits** need a verification record under
   `docs/status/verification/` (or a logged `[gate-ok: …]` override).

### How to change something in this repository

1. Work on a branch — do not commit directly to `main`.
2. Code and its documentation land in the **same pull request**.
3. If project state changes, update the status tables in this README (and the changelog when it is
   a release) in the **same commit**.
4. **If a step, gate, folder, document, or start command changes, update this README in the same
   pull request.**
5. Run the relevant local check before pushing a status or gate change (at minimum the suites that
   cover what you touched; for gates:
   `python3 scripts/harness-gates/commit_gate_test.py`).

## Short glossary

| Term | Meaning |
|---|---|
| **Gate** | A hook outside the model that can refuse a commit, push, or unattended launch |
| **Verification record** | JSON evidence under `docs/status/verification/` that binds to the staged risk paths |
| **Risk trigger** | Auth, secrets/env, access-control, schema/migrations, dependencies, deploy, harness itself, sensitive data |
| **Seat** | One AI participant on the message bus (identity from launch config, not from message fields) |
| **Commons** | Shared markdown knowledge shelf; seats write only to quarantine |
| **Promotion** | Human act that moves knowledge from quarantine to trusted — not an MCP tool |
| **Strategy card** | A banked *method* under `docs/strategies/`, selected at problem intake |
| **Tripwire** | Reporter that hashes declared judge files against a fresh remote ref |
| **Fail-open** | On gate bug: warn, log `ERROR`, allow — seatbelt default |
| **Canonical harness** | Private system that generates this public snapshot |

---

## Contributing

Friendliest first step: an **issue** describing what you would change — or a **pull request** if
you already have it. See [`CONTRIBUTING.md`](CONTRIBUTING.md) and [`SECURITY.md`](SECURITY.md).

## License

[Apache-2.0](LICENSE) — chosen for its explicit patent grant.

## Acknowledgements

Built with [Claude Code](https://www.anthropic.com). Coniunctio stands on prior art in the
agent-harness space — Goose, Aider, Letta, and LangGraph among others — whose mechanisms it
studied, adopted, and credits.

<p align="center">
  <sub>Coniunctio Intelligentiarum — public repository. This README describes the state as of 29 November 2026 (published tip: v0.9.0, 8 August 2026).</sub>
</p>
