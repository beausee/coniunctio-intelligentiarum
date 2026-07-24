# Coniunctio Intelligentiarum
### *the union of intelligences*

**A harness that bridges a human mind and an AI mind — taking the best of how each one thinks and making it work better for the other, with the human always on top.**

> *A control that must be invited is not a boundary.*

Coniunctio Intelligentiarum — *the union of intelligences*, or **Coniunctio** for short — is a harness and project template for working with autonomous coding agents ([Claude Code](https://www.anthropic.com) today, model-agnostic by design).

A human mind and an AI mind do not work the same way. A person recalls what's relevant without trying; an agent has to be *told* to look. A person carries a lifetime of hard-won strategies and matches the right one by instinct; an agent re-derives its approach from scratch every session. A person forgets a rule slowly; an agent can drop it silently the moment its context is summarized. **Coniunctio closes those gaps** — it gives the agent structural memory, an accumulating repertoire of *how* to solve, and rules it cannot skip — so the two intelligences reinforce each other instead of each failing where it is weakest.

It was extracted from a working private system. It is early, and honest about what it does and does not do.

## Why it exists

Because the two minds differ, the naive way to make an agent reliable — *prohibitions in prose*, "never ship without tests," "always run the security check" — breaks. And it breaks in ways that are measured, not opinion:

- **Prohibitions decay.** Constraints shaped "never do X without Y" lose adherence over a long session — and they fail *silently*, while every other signal still looks healthy. Context compaction can delete them outright.
- **Self-checking doesn't work.** An agent that writes the code *and* writes the test for it measures its own imagination, not the world. A tool can report 92% on a corpus it invented and 8.8% on reality.

So Coniunctio is built on one conclusion: **the bridge has to be structural, not procedural.** A hook that runs *outside* the model — that the model never decides whether to run — holds where a rule in a prompt does not. Everything here follows from that.

*The full reasoning is in [`docs/design/`](docs/design/): [enforcement-not-prose](docs/design/enforcement-not-prose.md), [memory-and-recall](docs/design/memory-and-recall.md), [strategy-repertoire](docs/design/strategy-repertoire.md), and [why-tests-pass-but-tools-are-weak](docs/design/why-tests-pass-but-tools-are-weak.md).*

## What's inside

- **Unskippable gates** — commit-boundary hooks that block a risk-triggering change carrying no verification evidence. Enforcement as a mechanism, not a request.
- **Memory & recall** — a tiny always-on index injected at session start, with full detail pulled on demand, so *"we've solved this before"* is in front of the agent with nothing to remember.
- **The strategy repertoire** — the agent banks the *method* it used, not only the fix, and is shown the best-fit strategy at the start of the next problem. A human skill, rebuilt in a form an AI can run.
- **The adopt-and-improve loop** — survey prior art *before* building, and prove a tool does its job *before* calling it done.
- **A model-agnostic operating contract** — roles, gates, and workflow that don't assume a particular vendor ([`AGENTS.md`](AGENTS.md)).

## How it works

Coniunctio is three layers: **thin, unskippable mechanisms** (hooks that run outside the model, in [`scripts/harness-gates/`](scripts/harness-gates/)) + **per-project content** (your gates, your strategies) + **template machinery**. The mechanisms use Claude Code's hook system today; the contract and methodology are vendor-neutral.

## Design principles

- **Structural, not procedural.** If a control can be skipped or forgotten, it isn't one.
- **Human always on top.** The agent proposes; the human decides what matters — merges, money, anything irreversible.
- **Honest about limits.** A tool that *looks* like it works but doesn't is worse than one that admits its edge. Coniunctio writes its own failures down.
- **Adopt, don't reinvent.** Prior art is raw material, never a rival. Coniunctio borrows good mechanisms openly and credits them.

## Status & honest limits

Coniunctio is **early** — extracted from a private system where it runs and is proven on real work, but young as a standalone project.

- The enforcement / recall / repertoire hooks are **built for Claude Code** and use its hook system. The methodology is portable; the wiring is not yet.
- v1 of the verification gate accepts the *presence* of a well-formed evidence record; binding it to the specific diff is documented future work.
- Interfaces will change.

## Getting started

*(A full adoption guide lands with the first tagged release.)* In short: use Coniunctio as a project template, drop in `.claude/harness-gates.json` (`{"enabled": true}`) and register the hooks from [`.claude/settings.example.json`](.claude/settings.example.json), restart your agent session — and the gates and recall come online. Nothing activates in a project that hasn't opted in. Prove the gate any time: `python3 scripts/harness-gates/gate_test.py`.

## Why this repository is public

Coniunctio was built by one person, working with an AI, in private. It's public for two reasons:

1. **To give the work away.** The problems it addresses — agents that quietly stop following the rules, tools that pass their own tests and fail in the world — are everyone's problems right now. If these mechanisms help you, take them.
2. **To learn from people who know more.** This was built without a team. If you've solved a piece of this better, an issue or a pull request showing a stronger way is exactly what this repository is open for.

Look, borrow, challenge, improve.

## An invitation — help it grow

**Coniunctio is not finished, and it is not meant to be.** The ground under it moves — models grow more capable, and the way we actually work with them changes month to month — so a harness for that work can never be "done." It has to keep evolving, and it evolves best with more than one mind on it. That is the whole point of a *union of intelligences*: it grows as the intelligences in it grow.

So consider this an open invitation. If you build with agents, you have hit these problems too — and you have almost certainly solved a piece of them in a way we haven't seen. **Bring it.** Open an issue with a sharper idea. Send a pull request with a better mechanism. Tell us where it broke for you, or simply show us how *you* work differently. Every one of those makes the union stronger. The maintainer merges and the human always stays on top — but the *direction* of this project is meant to be shaped by the people who use it.

## Contributing

New here and want to help? The friendliest first step is an **issue** describing what you'd change — or a **pull request** if you already have it. All contributions come in by **fork → pull request**; the maintainer reviews and merges — nothing lands without that. Contributors sign a lightweight **Contributor License Agreement (CLA)** so changes can be safely maintained. See [`CONTRIBUTING.md`](CONTRIBUTING.md) and [`SECURITY.md`](SECURITY.md).

## License

[Apache-2.0](LICENSE) — chosen for its explicit patent grant, the norm in this field.

## Acknowledgements

Built with [Claude Code](https://www.anthropic.com). Coniunctio stands on prior art in the agent-harness space — projects such as Goose, Aider, Letta, and LangGraph among others — whose mechanisms it studied, adopted, and credits.
