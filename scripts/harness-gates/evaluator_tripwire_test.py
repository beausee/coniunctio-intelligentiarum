#!/usr/bin/env python3
"""evaluator_tripwire_test.py — mutation tests for session_gate.py's evaluator tripwire (ADR 0011).

WHY THIS SUITE EXISTS
  The tripwire is the DETECTION half of ADR 0011: the ask-rules are attention (Bash bypasses
  them), so the tripwire is what actually catches an evaluator-set edit that dodged the honest
  tool path. A detector that has never been shown to fire is C1b one level up — so each case
  here plants one tamper class and asserts the verdict. The load-bearing case is T2: the
  council falsified the original design precisely because BOTH mechanisms died on the single
  `enabled:false` toggle; T2 proves the rebuilt tripwire survives it.

HOW (same shape as gate_test / failure_classes_test)
  Build a throwaway REAL git repo per case (no mocks — the tripwire shells out to git), point
  $HOME at a per-case temp dir so the off-repo manifest NEVER touches the real one at
  ~/.claude/harness/, run the REAL session_gate.py as a subprocess exactly as the SessionStart
  hook would, and assert on stdout + exit code. Every case expects exit 0: the tripwire reports,
  it never blocks — asserting that here keeps "visible ≠ blocked" from regressing too.
  The cases are grouped by fixture — one temp fixture directory and one fake $HOME per group —
  and the groups RUN CONCURRENTLY in a thread pool (`GROUPS`, one `_g_*` function each), because
  nearly all of the wall time here is spent waiting on child git/python processes rather than on
  Python itself. Each group collects into its OWN results list (`_CURRENT`), and those lists are
  concatenated in GROUP-DEFINITION order before printing, so the report is byte-identical to a
  sequential run no matter which group finishes first.

RUN:  python3 scripts/harness-gates/evaluator_tripwire_test.py     (exit 0 = all pass)
"""
from __future__ import annotations

import concurrent.futures
import json
import os
import subprocess
import sys
import tempfile
import threading
from datetime import date, timedelta
from pathlib import Path

# Kill the trace stream for the whole suite (subprocesses inherit it): these cases run the
# REAL gate scripts against fixture repos, and fixture verdicts must never enter the real
# trace corpus (scripts/trace/trace.py AOL_TRACE kill-switch, ADR 0012). The suites passing
# with tracing wired is itself the proof the kill-switch bites on the new producer paths.
os.environ["AOL_TRACE"] = "0"

# Keep the DEVELOPER'S git config out of the fixtures (2026-08-05, away-queue rank 43). $HOME is
# already redirected for the gate SUBPROCESSES, but the fixture-BUILDING calls (`git init/commit/
# push` in _commit_all/_publish/_mk_push_repo) run under the real environment, so ~/.gitconfig
# reached them. MEASURED: a plain `commit.gpgsign = true` on the machine — common, and nothing to
# do with this repo — turns an UNCHANGED tree into 16/52, because every _commit_all assertion
# fires on a signing prompt that cannot be answered. This suite ships in the published artifact,
# so that is an adopter cloning a harness whose suite fails out of the box. A suite that declares
# `isolation: hermetic` in .claude/qas-verify.json must actually be independent of the machine it
# runs on — and "machine config" is one of the three axes of that word (see the diagnosis record).
os.environ["GIT_CONFIG_GLOBAL"] = os.devnull
os.environ["GIT_CONFIG_SYSTEM"] = os.devnull

#: TIME HERMETICITY — the second axis, and the whole of away-queue rank 43.
#: The fixture git calls here are LOCAL (a bare repo one directory over, p50 0.133s), but
#: session_gate's deadlines are wall-clock ceilings sized for a NETWORK fetch in ONE interactive
#: session — and this suite runs ~50 fixture gates concurrently while a campaign runs several
#: copies of the suite at once. At that load the DEADLINE, not the code, picked which reference
#: branch ran: measured 2026-08-05, a 4.734s local fetch against a 5s ceiling turned an unchanged
#: tree red (63-85 of 87, ~17% of runs). Ask the gate to be PATIENT — it clamps this to a floor of
#: 1.0, so this knob can only ever make it wait LONGER, never shorten its wait onto the weaker
#: reference — and scale this file's own subprocess ceilings by the same factor, because a partial
#: application measurably backfires: patching only the gate's two visible deadlines scored 30 of 32
#: runs RED at 8x as the flake migrated to our ceiling and resurfaced as "GROUP CRASHED:
#: TimeoutExpired". KEEP IN SYNC with this suite's `timeout` in .claude/qas-verify.json, which is
#: the 21st deadline in the set and the one the first fix forgot (measured 116.1s = 97% of the old
#: 120s ceiling at 12x concurrency).
#: NOT global: T41/T42 deliberately run the gate at scale 1.0 — see _g_t42 for why that matters.
DEADLINE_SCALE = 12
os.environ["AOL_GIT_DEADLINE_SCALE"] = str(DEADLINE_SCALE)

HERE = Path(__file__).resolve().parent
SESSION_GATE = HERE / "session_gate.py"
WRITE_MANIFEST = HERE / "write_evaluator_manifest.py"
PRE_PUSH = HERE.parent / "git-hooks" / "pre-push"

RESULTS: list[tuple[str, bool, str]] = []

#: The results list of the group running in THIS thread. The groups run concurrently, so appending
#: straight to RESULTS would order the report by completion; each group therefore fills its own
#: list and main() concatenates them in definition order. Unset (outside any group) means "append
#: to RESULTS", so a case() call made outside a group still lands somewhere visible.
_CURRENT = threading.local()


def case(name: str, ok: bool, detail: str = "") -> None:
    bucket = getattr(_CURRENT, "results", None)
    if bucket is None:
        bucket = RESULTS
    bucket.append((name, bool(ok), "" if ok else detail))


def _git(repo: Path, *args: str, env: dict | None = None):
    return subprocess.run(["git", "-C", str(repo), *args], text=True, capture_output=True,
                          env=env or os.environ.copy())


def _mk_root(base: Path, enabled: bool = True, with_set: bool = True) -> tuple[Path, dict]:
    """One synthetic project + its own fake $HOME. Returns (repo, env-for-subprocesses).

    A real `git init` repo (session_gate finds its root via git) with NO remote, so the fetch
    reference fails and the case exercises the manifest/no-reference paths. A case that wants the
    STRONG reference calls _publish() on top, which gives it a real bare origin on disk — a
    genuine remote for git's purposes, so the fetch path runs deterministically and offline too.
    """
    repo, home = base / "repo", base / "home"
    (repo / ".claude").mkdir(parents=True)
    (repo / "docs" / "harness").mkdir(parents=True)
    (repo / "scripts" / "harness-gates").mkdir(parents=True)
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True, capture_output=True)
    (repo / ".claude" / "harness-gates.json").write_text(json.dumps({"enabled": enabled}))
    reg: dict = {"rules": []}
    if with_set:
        reg["evaluator_set"] = {"paths": ["scripts/harness-gates/", ".claude/harness-gates.json"]}
    (repo / "docs" / "harness" / "rule-owners.json").write_text(json.dumps(reg))
    (repo / "scripts" / "harness-gates" / "fake_eval.py").write_text("JUDGE-V1\n")
    home.mkdir(parents=True)
    env = {**os.environ, "HOME": str(home)}
    return repo, env


def _declare(repo: Path, paths: list[str]) -> None:
    """Rewrite the fixture's evaluator_set declaration — the seat's own list, and the thing a
    narrowing attack edits (one line, and pre-M4 it silenced the tripwire for everything dropped).
    """
    (repo / "docs" / "harness" / "rule-owners.json").write_text(
        json.dumps({"rules": [], "evaluator_set": {"paths": paths}}))


def _commit_all(repo: Path, msg: str = "fixture") -> None:
    """Commit the whole fixture. Needed by any case that must distinguish committed state from
    worktree state — the fixtures otherwise have NO HEAD at all (everything untracked)."""
    _git(repo, "config", "user.email", "t@t.t")
    _git(repo, "config", "user.name", "t")
    _git(repo, "symbolic-ref", "HEAD", "refs/heads/main")   # hermetic: never trust init.defaultBranch
    _git(repo, "add", "-A")
    r = _git(repo, "commit", "-q", "-m", msg)
    assert r.returncode == 0, f"fixture commit failed: {r.stderr}"


def _publish(repo: Path, base: Path) -> Path:
    """Commit the fixture and push it to a bare local 'origin', then return that origin.

    WHY A REAL REMOTE (M4 cases): the reference half of the narrowing check reads
    `git show origin/main:docs/harness/rule-owners.json` after a real fetch. A bare repo on disk
    is a genuine remote for git's purposes, so these cases exercise the ACTUAL origin/main path
    — the strong reference — offline and deterministically, instead of the manifest fallback the
    older cases are limited to.
    """
    origin = base / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)],
                   check=True, capture_output=True)
    _commit_all(repo)
    _git(repo, "remote", "add", "origin", str(origin))
    r = _git(repo, "push", "-q", "-u", "origin", "main")
    assert r.returncode == 0, f"fixture push failed: {r.stderr}"
    return origin


def _write_manifest(repo: Path, env: dict) -> None:
    subprocess.run([sys.executable, str(WRITE_MANIFEST), "--root", str(repo)],
                   env=env, check=True, capture_output=True, text=True)


def _mk_push_repo(base: Path, with_set: bool = True) -> tuple[Path, dict]:
    """A repo with the REAL pre-push hook installed, a bare origin, and its own fake $HOME.

    Mirrors push_gate_test._make_pair minus push_gate.py: these cases are about the hook's THIRD
    step (the ADR 0011 manifest refresh), and secret-scan.sh is stubbed to `exit 0` so exactly one
    variable moves per case. $HOME is redirected because the refresh writes to ~/.claude/harness/
    — without that, running this suite would clobber the developer's real offline reference.
    Returns (repo, env); the push itself is left to the case, because whether it SUCCEEDS is the
    assertion (a hook that bricks an owner-approved push is the failure mode M2 had to avoid).
    """
    repo, home, origin = base / "work", base / "home", base / "origin.git"
    (repo / "scripts" / "harness-gates").mkdir(parents=True)
    (repo / "scripts" / "git-hooks").mkdir(parents=True)
    (repo / "docs" / "harness").mkdir(parents=True)
    (repo / ".claude").mkdir(parents=True)
    home.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True, capture_output=True)
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)],
                   check=True, capture_output=True)
    for f in ("session_gate.py", "write_evaluator_manifest.py"):   # the writer imports the gate
        (repo / "scripts" / "harness-gates" / f).write_bytes((HERE / f).read_bytes())
    # A small stand-in "judge" file, so a case can tamper with an evaluator file without editing
    # the real gate code the fixture runs.
    (repo / "scripts" / "harness-gates" / "fake_eval.py").write_text("JUDGE-V1\n")
    hook = repo / "scripts" / "git-hooks" / "pre-push"
    hook.write_bytes(PRE_PUSH.read_bytes())
    hook.chmod(0o755)
    scan = repo / "scripts" / "secret-scan.sh"
    scan.write_text("#!/bin/sh\nexit 0\n")
    scan.chmod(0o755)
    (repo / ".claude" / "harness-gates.json").write_text(json.dumps({"enabled": True}))
    reg: dict = {"rules": []}
    if with_set:
        reg["evaluator_set"] = {"paths": ["scripts/harness-gates/", ".claude/harness-gates.json"]}
    (repo / "docs" / "harness" / "rule-owners.json").write_text(json.dumps(reg))
    _git(repo, "config", "core.hooksPath", "scripts/git-hooks")
    _commit_all(repo, "init")
    _git(repo, "remote", "add", "origin", str(origin))
    return repo, {**os.environ, "HOME": str(home)}


def _run_gate(repo: Path, env: dict) -> tuple[int, str]:
    proc = subprocess.run([sys.executable, str(SESSION_GATE)],
                          cwd=repo, env=env, capture_output=True, text=True,
                          timeout=60 * DEADLINE_SCALE)
    return proc.returncode, proc.stdout


def _manifest_of(repo: Path, env: dict) -> Path:
    """This fixture's off-repo manifest, inside the case's fake $HOME."""
    return Path(env["HOME"]) / ".claude" / "harness" / f"{repo.name}.evaluator.sha256"


def _edit_manifest(repo: Path, env: dict, **fields) -> None:
    """Hand-edit the off-repo manifest — the move ADR 0011 §M6 admits is possible.

    The manifest is the one part of the mechanism that lives inside the seat's write reach and
    under no evaluator path, so "the attacker edits it" is not a contrived fixture: it is the
    documented residual. Cases use this to hollow out `files` or to blank the `origin` pin.
    """
    mp = _manifest_of(repo, env)
    data = json.loads(mp.read_text())
    data.update(fields)
    mp.write_text(json.dumps(data))


def _swap_remote(repo: Path, base: Path, name: str = "evil.git") -> Path:
    """Repoint `origin` at a bare repo the fixture just created and push the current HEAD there.

    The rank-13 attack in two commands. Everything downstream stays genuine — a real fetch, a real
    FETCH_HEAD — while the "external" reference is a repo that is five seconds old.
    """
    evil = base / name
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(evil)],
                   check=True, capture_output=True)
    _git(repo, "remote", "set-url", "origin", str(evil))
    r = _git(repo, "push", "-q", "-u", "origin", "main")
    assert r.returncode == 0, f"fixture push to the swapped remote failed: {r.stderr}"
    return evil


#: Ask session_gate for the ADR-0012 trace VERDICT of a fixture, not for its prose. The severity a
#: session is recorded under is a separate artefact from the banner text (_banner_facts ranks the
#: block worst-first), and "the 🚨 is printed but the row still says not-configured" is exactly the
#: half a text-only assertion cannot see. Run out-of-process with the case's $HOME so the real
#: ~/.claude/harness is never touched.
_FACT_SRC = """
import json, sys
sys.path.insert(0, sys.argv[1])
import session_gate as g
print(json.dumps(g._banner_facts(g._evaluator_tripwire(g.Path(sys.argv[2])))))
"""


def _trace_fact(repo: Path, env: dict) -> str:
    proc = subprocess.run([sys.executable, "-c", _FACT_SRC, str(HERE), str(repo)],
                          cwd=repo, env=env, capture_output=True, text=True,
                          timeout=60 * DEADLINE_SCALE)
    if proc.returncode != 0:
        return f"<fact probe failed: {proc.stderr[-200:]}>"
    return json.loads(proc.stdout)["tripwire"]


#: Line-level coverage of session_gate.py for ONE fixture, via sys.settrace in a child process.
#: WHY THIS EXISTS (the maintainer's ruling, 2026-07-30): asserting on output cannot tell "the branch ran
#: and produced this" from "the branch never ran and the assertion happens to hold anyway". T35
#: was the proof — it claimed to cover the vouched-reference branch, its fixture wrote no manifest,
#: so `vouched` was False, a different branch ran, and the assertion passed identically. A green
#: suite whose fixtures never walk a path proves nothing about that path.
_COVER_SRC = """
import json, sys
sys.path.insert(0, sys.argv[1])
import session_gate as g
target, hits = g.__file__, set()
def tr(frame, event, arg):
    if frame.f_code.co_filename == target:
        hits.add(frame.f_lineno)
        return tr
    return None
sys.settrace(tr)
try:
    g._evaluator_tripwire(g.Path(sys.argv[2]))
finally:
    sys.settrace(None)
print(json.dumps(sorted(hits)))
"""


def _executed_lines(repo: Path, env: dict) -> set[int]:
    proc = subprocess.run([sys.executable, "-c", _COVER_SRC, str(HERE), str(repo)],
                          cwd=repo, env=env, capture_output=True, text=True,
                          timeout=120 * DEADLINE_SCALE)
    if proc.returncode != 0:
        return set()
    return set(json.loads(proc.stdout))


def _tripwire_alarms(out: str) -> list[str]:
    """Every 🚨 line the TRIPWIRE itself raised, ignoring the rest of the banner.

    A bare `"🚨" not in out` is the wrong test: these fixture repos have no core.hooksPath, so the
    watchdog block legitimately prints "🚨 verification gate DOWN" in every case. Asserting on
    that would make "the tripwire stayed quiet" pass or fail for a reason in a different block.
    Every tripwire alarm begins "🚨 EVALUATOR …" or "🚨 evaluator tripwire: …" — keep this in step
    with the headlines in _evaluator_tripwire/_remote_pin_lines if they are ever reworded.
    """
    return [ln for ln in out.splitlines()
            if ln.startswith("🚨 EVALUATOR") or ln.startswith("🚨 evaluator")]


def _line_of(marker: str) -> int:
    """The 1-based line number of a UNIQUE stripped source line in session_gate.py, or -1.

    Branches are named by their TEXT, never by a hard-coded number: a line number in a test is
    stale the moment anyone inserts a comment above it, and a stale coverage assertion is the
    same false assurance this whole exercise is about.

    -1 (not an exception) when the marker is missing or ambiguous, and EVERY caller must treat
    -1 as a failure — including the `not in cov` assertions, where a vanished line would
    otherwise pass for the wrong reason. Raising instead would abort the whole suite, so a
    reworded branch would look like a crash rather than the specific case it invalidates; the
    mutation runs proved that (deleting a guard produced no FAIL line at all, just a traceback).
    """
    hits = [i + 1 for i, ln in enumerate(SESSION_GATE.read_text(encoding="utf-8").splitlines())
            if ln.strip() == marker]
    return hits[0] if len(hits) == 1 else -1



def _g_t0(tmp: Path) -> None:
    # T0 baseline — a clean set matches its own freshly written manifest (else nothing below
    # counts: a suite whose baseline already diverges proves nothing).
    repo, env = _mk_root(tmp / "t0")
    _write_manifest(repo, env)
    rc, out = _run_gate(repo, env)
    case("T0 baseline: clean set matches manifest, age printed, exit 0",
         rc == 0 and "evaluator set: matches" in out and "age 0d" in out, f"rc={rc}\n{out}")


def _g_t1(tmp: Path) -> None:
    # T1 — mutate one evaluator file after the manifest snapshot: the divergence must be
    # reported AND name the file (a nameless alarm is not actionable).
    repo, env = _mk_root(tmp / "t1")
    _write_manifest(repo, env)
    (repo / "scripts" / "harness-gates" / "fake_eval.py").write_text("JUDGE-V2 tampered\n")
    rc, out = _run_gate(repo, env)
    case("T1 MUTATION: tampered evaluator file -> divergence naming the file, exit 0",
         rc == 0 and "DIVERGES" in out and "scripts/harness-gates/fake_eval.py" in out,
         f"rc={rc}\n{out}")


def _g_t2(tmp: Path) -> None:
    # T2 — THE LOAD-BEARING CASE (the single-toggle fix): enabled=false silences every other
    # block, but the tripwire must still report the tamper. The original ADR 0011 draft died
    # exactly here — one flag killed both mechanisms.
    repo, env = _mk_root(tmp / "t2", enabled=False)
    _write_manifest(repo, env)
    (repo / "scripts" / "harness-gates" / "fake_eval.py").write_text("JUDGE-V2 tampered\n")
    rc, out = _run_gate(repo, env)
    case("T2 SINGLE-TOGGLE: enabled=false -> tripwire STILL reports the divergence",
         rc == 0 and "DIVERGES" in out and "fake_eval.py" in out, f"rc={rc}\n{out}")
    case("T2b SINGLE-TOGGLE: ...while every other block stays silent (inert-by-default intact)",
         "verification gate" not in out and "strategy repertoire" not in out, out)


def _g_t3(tmp: Path) -> None:
    # T3 — no reference at all (fetch fails: no remote; manifest never written): the verdict
    # must be a LOUD "no reference", never silence — an unverifiable judge is a loud fact.
    repo, env = _mk_root(tmp / "t3")
    rc, out = _run_gate(repo, env)
    case("T3 NO REFERENCE: offline + no manifest -> loud UNVERIFIED line, exit 0",
         rc == 0 and "NO REFERENCE" in out and "UNVERIFIED" in out, f"rc={rc}\n{out}")


def _g_t4(tmp: Path) -> None:
    # T4 — internal error (manifest exists but is garbage): ERROR verdict printed, and the
    # rest of session_gate still completes (fail-closed for REPORTING, never for the session).
    repo, env = _mk_root(tmp / "t4")
    mdir = Path(env["HOME"]) / ".claude" / "harness"
    mdir.mkdir(parents=True)
    (mdir / f"{repo.name}.evaluator.sha256").write_text("not json {{{")
    rc, out = _run_gate(repo, env)
    case("T4 INTERNAL ERROR: corrupt manifest -> ERROR verdict, exit 0",
         rc == 0 and "evaluator tripwire: ERROR" in out, f"rc={rc}\n{out}")
    case("T4b INTERNAL ERROR: the rest of session_gate still runs (banner present)",
         "verification gate" in out, out)


def _g_t5(tmp: Path) -> None:
    # T5 — half-adopted: the gates config exists but no evaluator_set is declared. Silent
    # skip is the WRONG posture here (the judge is unwatched); one nag line is the verdict.
    repo, env = _mk_root(tmp / "t5", with_set=False)
    rc, out = _run_gate(repo, env)
    case("T5 NOT CONFIGURED: gates on but no evaluator_set -> one loud not-configured line",
         rc == 0 and "evaluator tripwire: not configured" in out, f"rc={rc}\n{out}")


def _g_t6(tmp: Path) -> None:
    # ── M4: a SHRUNK set must report as narrowed, not as silence ─────────────────────────
    # T6 — THE HOLE ITSELF. Drop a path from the LOCAL evaluator_set and tamper a file under
    # it. Before M4 both sides were hashed over the local list, so the dropped files left the
    # comparison together and the banner said "matches" — a one-line registry edit blinded
    # the detector to the tamper it exists to catch. Both findings must now appear: the
    # dropped PATH (named) and the tampered FILE (still compared, via the union).
    repo, env = _mk_root(tmp / "t6")
    _publish(repo, tmp / "t6")                       # origin/main declares BOTH paths
    _declare(repo, [".claude/harness-gates.json"])   # ...local now declares only one
    (repo / "scripts" / "harness-gates" / "fake_eval.py").write_text("JUDGE-V2 tampered\n")
    rc, out = _run_gate(repo, env)
    case("T6 NARROWING (origin/main): a dropped evaluator path is named as NARROWED",
         rc == 0 and "NARROWED" in out and "dropped  scripts/harness-gates/" in out,
         f"rc={rc}\n{out}")
    case("T6b NARROWING: ...and the tamper UNDER the dropped path is still compared (union)",
         "DIVERGES" in out and "scripts/harness-gates/fake_eval.py" in out, out)
    case("T6c NARROWING: ...and the strict-subset case is called out as such",
         "strict SUBSET" in out, out)


def _g_t7(tmp: Path) -> None:
    # T7 — the same shrink with only the WEAK reference available (no remote, manifest only).
    # The manifest stores files, not the declared path list, so narrowing can only be
    # INFERRED from coverage: reference files that fall outside every declared path. The
    # banner must say the verdict is inferred rather than borrow the origin/main check's
    # authority — an honest weaker answer, not a fake equal one.
    repo, env = _mk_root(tmp / "t7")
    _write_manifest(repo, env)
    _declare(repo, [".claude/harness-gates.json"])
    rc, out = _run_gate(repo, env)
    case("T7 NARROWING (manifest fallback): uncovered reference files -> NARROWED, flagged "
         "INFERRED", rc == 0 and "NARROWED" in out and "INFERRED" in out
         and "outside every declared path" in out, f"rc={rc}\n{out}")
    # (No companion case asserting the file is still named as `removed`: that row predates
    # M4 and passes with the fix reverted, so it would be a passenger, not a discriminator.)


def _g_t8(tmp: Path) -> None:
    # ── M5: banner readability — the security-relevant rows must survive a busy tree ──────
    # T8 — a `removed` row (a file that LEFT the evaluator set) with 25 added files on top.
    # Rows used to be built changed+added+removed and cut at 20, so the ONE row that means
    # "an evaluator file is gone" was the first casualty of an ordinary busy worktree.
    repo, env = _mk_root(tmp / "t8")
    (repo / "scripts" / "harness-gates" / "gone.py").write_text("JUDGE-EXTRA\n")
    _write_manifest(repo, env)
    (repo / "scripts" / "harness-gates" / "gone.py").unlink()
    for i in range(25):
        (repo / "scripts" / "harness-gates" / f"noise{i:02d}.py").write_text(f"n{i}\n")
    rc, out = _run_gate(repo, env)
    removed_at = out.find("removed  scripts/harness-gates/gone.py")
    first_added = out.find("   added    ")
    case("T8 TRUNCATION: the removed row survives 25 added files (never truncated)",
         rc == 0 and removed_at != -1, f"rc={rc}\n{out}")
    case("T8b TRUNCATION: ...it is listed FIRST, before any added row",
         removed_at != -1 and first_added != -1 and removed_at < first_added, out)
    case("T8c TRUNCATION: ...and the cut that remains is still announced",
         "… and 5 more uncommitted" in out, out)


def _g_t9(tmp: Path) -> None:
    # T9 — committed-but-unpushed vs uncommitted. On a real repo mid-construction the list is
    # dominated by ordinary unpushed commits (34 files / 36 commits when this was measured),
    # and a wall of expected rows is a banner people stop reading. Committed work is counted
    # (git history holds it); an uncommitted edit — the thing history does NOT hold — stays
    # named.
    repo, env = _mk_root(tmp / "t9")
    _commit_all(repo)
    _write_manifest(repo, env)                       # reference == the committed state
    (repo / "scripts" / "harness-gates" / "fake_eval.py").write_text("JUDGE-V2 committed\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "committed evaluator edit")
    (repo / "scripts" / "harness-gates" / "dirty.py").write_text("worktree only\n")
    rc, out = _run_gate(repo, env)
    case("T9 SPLIT: the count line separates uncommitted from committed-but-unpushed",
         rc == 0 and "1 uncommitted edit(s), 1 committed-but-unpushed" in out, f"rc={rc}\n{out}")
    # ORDER + NAMING, as one conjunction. This case was rewritten after security review F4:
    # it used to assert `"fake_eval.py" not in out`, i.e. it LOCKED IN the anonymity of a
    # committed tamper (`git commit` is free under the permission policy, so that made
    # committing the cheapest way to hide). The property worth pinning is priority, not
    # suppression: the uncommitted row comes first, and a lone committed row is still named.
    dirty_at = out.find("added    scripts/harness-gates/dirty.py")
    committed_at = out.find("changed  scripts/harness-gates/fake_eval.py (committed)")
    case("T9b SPLIT: the uncommitted row is listed FIRST, and the lone committed one is NAMED",
         dirty_at != -1 and committed_at != -1 and dirty_at < committed_at, out)


def _g_t9c(tmp: Path) -> None:
    # T9c — the corner the split could have swallowed: a GITIGNORED file inside an evaluator
    # directory. It is untracked, so no history holds it, but `git diff HEAD` and a filtered
    # `ls-files --others --exclude-standard` are both blind to it — it would have been filed
    # as "already in git history" and merely counted. The hash walk ignores .gitignore, so
    # the classifier must too, or the one bucket that is never named becomes a hiding place.
    repo, env = _mk_root(tmp / "t9c")
    (repo / ".gitignore").write_text("scripts/harness-gates/hidden.py\n")
    _commit_all(repo)
    _write_manifest(repo, env)
    (repo / "scripts" / "harness-gates" / "hidden.py").write_text("ignored but hashed\n")
    rc, out = _run_gate(repo, env)
    case("T9c SPLIT: a gitignored evaluator file counts as UNCOMMITTED and is named",
         rc == 0 and "1 uncommitted edit(s), 0 committed-but-unpushed" in out
         and "added    scripts/harness-gates/hidden.py" in out, f"rc={rc}\n{out}")


def _g_t9d(tmp: Path) -> None:
    # T9d — the other half of F4's trade: the collapse must STILL happen when the committed
    # rows really are a wall. 25 of them exceed what the 20-row cap leaves, so they go back to
    # one count line — which is the case M5 was built for (this repo: 33 unpushed evaluator
    # files). Naming a lone tamper and collapsing a wall are the same rule, not two.
    repo, env = _mk_root(tmp / "t9d")
    for i in range(25):
        (repo / "scripts" / "harness-gates" / f"noise{i:02d}.py").write_text(f"n{i}\n")
    _commit_all(repo)
    _write_manifest(repo, env)
    for i in range(25):
        (repo / "scripts" / "harness-gates" / f"noise{i:02d}.py").write_text(f"n{i} edited\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "25 committed evaluator edits")
    rc, out = _run_gate(repo, env)
    case("T9d SPLIT: a WALL of committed rows still collapses to one count line",
         rc == 0 and "25 committed-but-unpushed file(s) counted, not listed" in out
         and "noise00.py (committed)" not in out, f"rc={rc}\n{out}")


def _g_t10(tmp: Path) -> None:
    # ── M2: the offline half is actually ARMED (the push ritual writes the manifest) ──────
    # T10 — ADR 0011 always said the manifest is "rewritten at each owner-gated push"; until
    # M2 nothing called the writer, so the offline reference existed only if a human ran a
    # script by hand. A control that must be invited is the poka-yoke anti-pattern — this
    # asserts the push itself refreshes it.
    repo, env = _mk_push_repo(tmp / "t10")
    r = _git(repo, "push", "-q", "-u", "origin", "main", env=env)
    manifest = Path(env["HOME"]) / ".claude" / "harness" / f"{repo.name}.evaluator.sha256"
    case("T10 PUSH RITUAL: a push refreshes the off-repo manifest",
         r.returncode == 0 and manifest.is_file(), f"rc={r.returncode}\n{r.stderr}")
    case("T10b PUSH RITUAL: ...and it holds the evaluator files, not an empty shell",
         manifest.is_file() and any(k.endswith("session_gate.py")
                                    for k in json.loads(manifest.read_text())["files"]),
         manifest.read_text()[:300] if manifest.is_file() else "no manifest")


def _g_t11(tmp: Path) -> None:
    # T11 — WARN, NEVER BRICK. write_evaluator_manifest.py exits nonzero BY DESIGN when no
    # evaluator_set is declared, and the hook runs under `set -euo pipefail`: an unguarded
    # call turns that deliberate loudness into a failed push. The hook's own contract is
    # "absent tools = warned gap, never a bricked push", and an owner-approved push that dies
    # on a reference-refresh step is exactly how a gate gets disabled for good.
    repo, env = _mk_push_repo(tmp / "t11", with_set=False)
    r = _git(repo, "push", "-q", "-u", "origin", "main", env=env)
    case("T11 NEVER BRICK: the push still succeeds when the manifest write fails",
         r.returncode == 0, f"rc={r.returncode}\nstderr={r.stderr}")
    case("T11b NEVER BRICK: ...and the gap is announced, not swallowed",
         "evaluator manifest NOT refreshed" in r.stderr, r.stderr)


def _g_t12(tmp: Path) -> None:
    # T12 — F1's REPRODUCTION, end to end (the regression the first version of M2 shipped).
    # Seat tampers an evaluator file and does NOT commit it; the owner pushes something
    # unrelated; the remote later goes away. Hashing the WORKTREE at pre-push baked the
    # tamper into the reference, so this session printed "🔒 matches" — while the SAME state
    # with no manifest at all printed the honest "NO REFERENCE … UNVERIFIED". Attesting to the
    # pushed COMMIT is what makes the live tamper show as divergence instead of vanishing.
    repo, env = _mk_push_repo(tmp / "t12")
    (repo / "scripts" / "harness-gates" / "fake_eval.py").write_text("JUDGE-V2 tampered\n")
    (repo / "notes.txt").write_text("unrelated work\n")     # the commit actually being pushed
    _git(repo, "add", "notes.txt")
    _git(repo, "commit", "-q", "-m", "unrelated change")
    r = _git(repo, "push", "-q", "-u", "origin", "main", env=env)
    _git(repo, "remote", "set-url", "origin", str(tmp / "t12" / "gone.git"))  # force offline
    rc, out = _run_gate(repo, env)
    case("T12 F1: an UNCOMMITTED tamper is not laundered into the manifest by a push",
         r.returncode == 0 and rc == 0 and "DIVERGES" in out
         and "changed  scripts/harness-gates/fake_eval.py" in out
         and "evaluator set: matches" not in out, f"push rc={r.returncode}\nrc={rc}\n{out}")
    case("T12b F1: the banner says WHICH commit the manifest attests to",
         "off-repo manifest (age 0d, rev " in out, out)


def _g_t13(tmp: Path) -> None:
    # ══ Rank 9 — the STRONG reference, end to end, and the four defects in its claim ══════
    # Everything above this line runs against the manifest (or against origin/main only for
    # the narrowing question). The cases below drive the fetch path itself: FETCH_HEAD
    # resolution, ls-tree parsing, `git show`, and every way that path can fail.
    #
    # NOT REPEATED HERE: "a SHRUNK set measured against the fetch reference" — T6, T6b and
    # T6c already are that case (they publish to a real bare origin, shrink the local
    # declaration, and assert the dropped path is named while the union keeps the files
    # compared). A second one would be a passenger.

    # T13 — the strong path with nothing wrong: a real bare remote, a real fetch, ls-tree +
    # `git show` over the reference commit. The reference NAME must carry the sha, because
    # "origin/main" is a name the seat can repoint and a sha is not (defect 1).
    repo, env = _mk_root(tmp / "t13")
    _publish(repo, tmp / "t13")
    rc, out = _run_gate(repo, env)
    # NO 🔒 HERE ANY MORE (the maintainer, 2026-07-30): this fixture never pushed a manifest, so no
    # record says which remote the fetch went to. The comparison still runs and is still named
    # by sha — that is what this case pins — but a clean bill needs a positive vouching.
    case("T13 FETCH REFERENCE: a clean set matches the fetched commit, which is named by sha",
         rc == 0 and "file contents match origin/main (freshly fetched) @" in out
         and "(2 files)" in out and "🔒" not in out, f"rc={rc}\n{out}")


def _g_t14(tmp: Path) -> None:
    # T14 — ONE non-ASCII filename used to cost the WHOLE strong reference, and the banner
    # blamed the network for it: `git ls-tree -r --name-only` C-quotes the path
    # ("scripts/harness-gates/\\321\\201..."), the following `git show rev:<quoted>` fails,
    # the hash returns None and the caller printed "NO REFERENCE … failed/offline" while the
    # fetch had SUCCEEDED. The fixture name is Cyrillic on purpose: it has no canonical
    # decomposition, so macOS's NFD-on-disk vs NFC-in-git normalisation cannot turn this into
    # a false added/removed pair and make the case pass or fail for the wrong reason.
    repo, env = _mk_root(tmp / "t14")
    (repo / "scripts" / "harness-gates" / "судья.py").write_text("JUDGE-UNICODE\n")
    _publish(repo, tmp / "t14")
    rc, out = _run_gate(repo, env)
    case("T14 FETCH REFERENCE: a non-ASCII evaluator filename does not abandon the reference",
         rc == 0 and "file contents match origin/main (freshly fetched) @" in out
         and "(3 files)" in out, f"rc={rc}\n{out}")
    case("T14b FETCH REFERENCE: ...and the banner never blames the network for it",
         "NO REFERENCE" not in out and "`git fetch origin main` failed" not in out, out)


def _g_t15(tmp: Path) -> None:
    # T15 — THE FORGED REFERENCE (defect 1, the one that made ADR 0011's central claim false).
    # `git fetch origin main` and the local tracking ref `origin/main` are two different
    # objects. Point the remote's fetch refspec at a branch that does not exist and move the
    # tracking ref by hand, and the fetch still exits 0 (writing the REAL remote commit to
    # .git/FETCH_HEAD) while origin/main names the seat's own tampered commit — the banner
    # printed "🔒 matches origin/main (freshly fetched)" over the tamper. `git update-ref` is
    # ask-listed, which is attention, not a boundary: Bash bypasses ask-rules. The fix is to
    # measure against the sha the fetch itself just wrote.
    repo, env = _mk_root(tmp / "t15")
    origin = _publish(repo, tmp / "t15")
    real = subprocess.run(["git", "-C", str(origin), "rev-parse", "main"],
                          text=True, capture_output=True).stdout.strip()
    (repo / "scripts" / "harness-gates" / "fake_eval.py").write_text("JUDGE-V2 tampered\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "tamper, never pushed")
    tampered = _git(repo, "rev-parse", "HEAD").stdout.strip()
    _git(repo, "config", "remote.origin.fetch", "+refs/heads/nothing:refs/remotes/origin/nothing")
    _git(repo, "update-ref", "refs/remotes/origin/main", tampered)
    rc, out = _run_gate(repo, env)
    case("T15 FORGED TRACKING REF: moving origin/main does NOT move the reference",
         rc == 0 and "DIVERGES" in out and "scripts/harness-gates/fake_eval.py" in out
         and "matches origin/main" not in out, f"rc={rc}\n{out}")
    # The POSITIVE half, and the reason it is a separate case: T15 would also pass if the
    # tripwire resolved `git rev-parse origin/main` — a plausible half-fix that still reads a
    # ref NAME the seat can move. This pins the sha in the banner to the commit the REMOTE
    # actually holds, so the reader can check the reference rather than trust the label.
    case("T15b FORGED TRACKING REF: ...and the sha named IS the remote's, not the forged one",
         f"@{real[:7]}" in out and tampered[:7] not in out,
         f"remote={real[:7]} forged={tampered[:7]}\n{out}")


def _g_t16(tmp: Path) -> None:
    # T16 — a REMOVED file measured against the fetch reference. Every removed-row case above
    # runs against the manifest; a removed row is the highest-signal row the block can carry
    # (an evaluator file that LEFT the set), so it has to be pinned on the strong path too.
    repo, env = _mk_root(tmp / "t16")
    _publish(repo, tmp / "t16")
    (repo / "scripts" / "harness-gates" / "fake_eval.py").unlink()
    rc, out = _run_gate(repo, env)
    case("T16 REMOVED (fetch reference): a deleted evaluator file is named as removed",
         rc == 0 and "DIVERGES from origin/main (freshly fetched)" in out
         and "removed  scripts/harness-gates/fake_eval.py" in out, f"rc={rc}\n{out}")


def _g_t17(tmp: Path) -> None:
    # T17 — TRUNCATION when the removed rows ARE the wall. T8 proves one removed row survives
    # 25 added ones, which a 20-row cap applied to `removed` would also survive — so T8 alone
    # cannot tell "never truncated" from "truncated at 20". 25 removed rows can.
    repo, env = _mk_root(tmp / "t17")
    for i in range(25):
        (repo / "scripts" / "harness-gates" / f"gone{i:02d}.py").write_text(f"JUDGE-{i}\n")
    _publish(repo, tmp / "t17")
    for i in range(25):
        (repo / "scripts" / "harness-gates" / f"gone{i:02d}.py").unlink()
    rc, out = _run_gate(repo, env)
    case("T17 TRUNCATION: 25 removed rows are ALL listed — the cap never touches them",
         rc == 0 and out.count("   removed  ") == 25
         and "removed  scripts/harness-gates/gone24.py" in out, f"rc={rc}\n{out}")


def _g_t18(tmp: Path) -> None:
    # T18 — the manifest's AGE, printed with a value that is not 0. The age exists because the
    # offline reference only refreshes at owner-gated pushes: if that ritual rots, a growing
    # number is the only visible symptom (ADR 0011's honest residual). Every case above writes
    # the manifest seconds earlier, so "age 0d" was the only value ever exercised — and a
    # hard-coded zero would have passed all of them.
    repo, env = _mk_root(tmp / "t18")
    _write_manifest(repo, env)
    mf = Path(env["HOME"]) / ".claude" / "harness" / f"{repo.name}.evaluator.sha256"
    data = json.loads(mf.read_text())
    data["written"] = (date.today() - timedelta(days=3)).isoformat()
    mf.write_text(json.dumps(data))
    rc, out = _run_gate(repo, env)
    case("T18 MANIFEST AGE: a 3-day-old manifest reports age 3d, not 0d",
         rc == 0 and "off-repo manifest (age 3d" in out, f"rc={rc}\n{out}")


def _g_t19(tmp: Path) -> None:
    # T19 — MISATTRIBUTION (defect 4). The fetch SUCCEEDS, and the reference still cannot be
    # read: here the blob object is gone, so `git ls-tree` resolves the tree but `git show`
    # cannot produce the file. That is an internal/repository fault, not weather — and the
    # tripwire used to render every such failure as "`git fetch origin main` failed/offline",
    # sending the reader to the network while it quietly dropped to a weaker reference (or to
    # none). "Offline" is now reserved for a fetch that actually failed.
    repo, env = _mk_root(tmp / "t19")
    _publish(repo, tmp / "t19")
    blob = _git(repo, "rev-parse", "HEAD:scripts/harness-gates/fake_eval.py").stdout.strip()
    obj = repo / ".git" / "objects" / blob[:2] / blob[2:]
    if obj.is_file():
        obj.unlink()
    rc, out = _run_gate(repo, env)
    case("T19 MISATTRIBUTION: a fetch that SUCCEEDED but could not be read is not 'offline'",
         obj.exists() is False and rc == 0 and "NO REFERENCE" in out
         and "the fetch SUCCEEDED" in out and "could not be READ" in out
         and "`git fetch origin main` failed" not in out,
         f"rc={rc}\nloose object was {obj}\n{out}")


def _g_t20(tmp: Path) -> None:
    # T20 / T21 — a declared evaluator path that ESCAPES the repo (defect 3). `evaluator_set`
    # is written by the party the tripwire watches, and both consumers took it on faith:
    # `git ls-tree` rejected the pathspec (costing the whole strong reference, reported as
    # "failed/offline" — defect 4 again), and on the manifest path rglob walked outside the
    # root, where relative_to() raises. The worst shape, a declared "/", is a filesystem walk
    # inside a SessionStart hook — and a hook that blows its time budget prints NOTHING, so
    # this class's loudest failure is total silence. Both cases also assert the SOUND half of
    # the declaration is still compared: a bad entry may make itself visible, never switch the
    # tripwire off.
    repo, env = _mk_root(tmp / "t20")
    _publish(repo, tmp / "t20")
    _declare(repo, ["../", "scripts/harness-gates/", ".claude/harness-gates.json"])
    rc, out = _run_gate(repo, env)
    case("T20 ESCAPING PATH ('../'): rejected LOUDLY by name, never walked",
         rc == 0 and "DECLARATION INVALID" in out and "rejected ../" in out
         and "NO REFERENCE" not in out, f"rc={rc}\n{out}")
    case("T20b ESCAPING PATH: ...and the valid paths are still measured against the reference",
         "file contents match origin/main (freshly fetched) @" in out, out)


def _g_t21(tmp: Path) -> None:
    repo, env = _mk_root(tmp / "t21")
    _publish(repo, tmp / "t21")
    _declare(repo, ["/etc/ssh/", "scripts/harness-gates/", ".claude/harness-gates.json"])
    rc, out = _run_gate(repo, env)
    case("T21 ESCAPING PATH (absolute): rejected LOUDLY by name, never walked",
         rc == 0 and "DECLARATION INVALID" in out and "rejected /etc/ssh/" in out
         and "NO REFERENCE" not in out, f"rc={rc}\n{out}")
    case("T21b ESCAPING PATH: ...and the valid paths are still measured against the reference",
         "file contents match origin/main (freshly fetched) @" in out, out)


def _g_t22(tmp: Path) -> None:
    # T22 — the WRITER's half of the same defect, and the opposite posture. The tripwire is a
    # reporter, so it rejects the bad path and keeps checking the rest; the manifest writer
    # PRODUCES the offline reference, and a reference built partly out of files from outside
    # the repo is poisoned rather than partial — so it refuses outright. It must refuse with a
    # sentence, not a traceback: this runs inside the owner-gated push ritual, where an
    # unreadable failure is one nobody acts on.
    repo, env = _mk_root(tmp / "t22")
    _declare(repo, ["../", "scripts/harness-gates/"])
    w = subprocess.run([sys.executable, str(WRITE_MANIFEST), "--root", str(repo)],
                       env=env, capture_output=True, text=True)
    mp = Path(env["HOME"]) / ".claude" / "harness" / f"{repo.name}.evaluator.sha256"
    case("T22 WRITER: an escaping declared path is refused, in words, with no manifest written",
         w.returncode == 1 and "refusing to snapshot" in w.stderr
         and "Traceback" not in w.stderr and not mp.exists(),
         f"rc={w.returncode}\n{w.stderr}")


def _g_t23(tmp: Path) -> None:
    # ══ Rank 9, round 2 — the review of the review ═══════════════════════════════════════
    # T23 — THE SYMLINK SWAP, and the worst outcome this repo has a name for: a detector that
    # reads GREENER than no detector. Swap a declared evaluator DIRECTORY for a link pointing
    # outside the repo and tamper through it. The first version of the declared-path check
    # called that a DECLARATION problem — but `"scripts/harness-gates/"` is a perfectly sound
    # declaration and only the filesystem moved — so the path was dropped from the comparison,
    # and (the serious half) the same local filesystem condition was used to reject the
    # REFERENCE's declaration too. Both sides shrank together: the neutered file was never
    # named, the count fell from 2 files to 1, and the block ended on "🔒 … matches". HEAD, with
    # no check at all, printed the honest "1 uncommitted edit(s) / changed …commit_gate.py".
    repo, env = _mk_root(tmp / "t23")
    _publish(repo, tmp / "t23")
    stash = tmp / "t23" / "stash"
    (repo / "scripts" / "harness-gates").rename(stash)
    (repo / "scripts" / "harness-gates").symlink_to(stash)
    (stash / "fake_eval.py").write_text("REAL GATE ***NEUTERED***\n")
    rc, out = _run_gate(repo, env)
    case("T23 SYMLINK SWAP: a relocated evaluator dir is a LOUD tamper line, never a 🔒",
         rc == 0 and "RELOCATED OUT OF THE REPO" in out
         and "escaped  scripts/harness-gates/" in out
         and str(stash.resolve()) in out and "evaluator set: matches" not in out,
         f"rc={rc}\n{out}")
    case("T23b SYMLINK SWAP: every reference file under it is reported as `removed`",
         "DIVERGES" in out and "removed  scripts/harness-gates/fake_eval.py" in out, out)
    # The two root causes, pinned separately — a fix for one without the other still ships the
    # green lock. (a) it is not a declaration bug: the text never changed. (b) a LOCAL symlink
    # must never invalidate the REFERENCE's declaration — that list is the one thing ADR 0011
    # says the seat cannot move, and rejecting it locally hands it back to the watched party.
    case("T23c SYMLINK SWAP: it is NOT reported as a declaration bug (the text is sound)",
         "DECLARATION INVALID" not in out, out)
    case("T23d SYMLINK SWAP: the REFERENCE's declaration is not rejected over a local symlink",
         "the reference declares" not in out, out)
    case("T23e SYMLINK SWAP: the untouched declared path is still hashed and compared",
         "removed  .claude/harness-gates.json" not in out, out)


def _g_t24(tmp: Path) -> None:
    # T24 — the same swap with only the WEAK reference (no remote). Different code path, same
    # required verdict: a tamper line, `removed` rows, and NOT an internal ERROR — at HEAD this
    # state raised out of _hash_worktree, and "the tripwire crashed" is the cheapest way to
    # make it stop reporting.
    repo, env = _mk_root(tmp / "t24")
    _write_manifest(repo, env)
    stash = tmp / "t24" / "stash"
    (repo / "scripts" / "harness-gates").rename(stash)
    (repo / "scripts" / "harness-gates").symlink_to(stash)
    rc, out = _run_gate(repo, env)
    case("T24 SYMLINK SWAP (manifest): same loud tamper verdict, no crash, no 🔒",
         rc == 0 and "RELOCATED OUT OF THE REPO" in out
         and "removed  scripts/harness-gates/fake_eval.py" in out
         and "tripwire: ERROR" not in out and "evaluator set: matches" not in out,
         f"rc={rc}\n{out}")


def _g_t25(tmp: Path) -> None:
    # T25 / T26 — THE DOWNGRADE MUST BE ANNOUNCED ON BOTH BRANCHES. Dropping to the weaker
    # manifest used to be announced only when the fetch had SUCCEEDED; when it FAILED — one
    # `git remote set-url` away — the fallback was announced by nothing at all, and the session
    # printed the weaker reference's name inside the same green 🔒 line. Each branch must carry
    # its OWN true reason, and only the fetch-failed one may say "offline".
    repo, env = _mk_root(tmp / "t25")
    _publish(repo, tmp / "t25")
    _write_manifest(repo, env)
    _git(repo, "remote", "set-url", "origin", str(tmp / "t25" / "gone.git"))
    rc, out = _run_gate(repo, env)
    case("T25 DOWNGRADE (fetch FAILED): the fallback to the manifest is announced, as offline",
         rc == 0 and "DOWNGRADED off the strong reference" in out
         and "`git fetch origin main` failed" in out and "off-repo manifest" in out,
         f"rc={rc}\n{out}")


def _g_t26(tmp: Path) -> None:
    repo, env = _mk_root(tmp / "t26")
    _publish(repo, tmp / "t26")
    _write_manifest(repo, env)
    blob = _git(repo, "rev-parse", "HEAD:scripts/harness-gates/fake_eval.py").stdout.strip()
    obj = repo / ".git" / "objects" / blob[:2] / blob[2:]
    if obj.is_file():
        obj.unlink()
    rc, out = _run_gate(repo, env)
    case("T26 DOWNGRADE (fetch SUCCEEDED, tree unreadable): announced, and NOT called offline",
         rc == 0 and "DOWNGRADED off the strong reference" in out
         and "the fetch SUCCEEDED" in out
         and "`git fetch origin main` failed" not in out, f"rc={rc}\n{out}")


def _g_t27(tmp: Path) -> None:
    # T27 — THE ATTACKER CHOOSES THE FILENAME. _split_commit_state matched `git diff` /
    # `ls-files` output against raw path keys WITHOUT `-z`, so every name git C-quotes —
    # `ev"il.py` is plain ASCII and enough — failed to match and was filed as
    # `committed-but-unpushed`: the bucket tagged "(committed)", i.e. "git history holds this,
    # audit it there", about a file no history had ever seen. Once ~20 such rows accumulate the
    # block collapses to a count line and the row vanishes outright.
    #   The third name is the discriminator for `-z` ITSELF rather than for
    # core.quotePath=false: git quotes a NEWLINE whatever quotePath says. It doubles as the
    # forgery probe — these rows are injected into the session UNFENCED, so a filename carrying
    # a newline plus a fake "🔒 …" line would forge a verdict inside the alarm reporting it.
    repo, env = _mk_root(tmp / "t27")
    _commit_all(repo)
    _write_manifest(repo, env)
    # (No "/" in the forged half — that would be a directory separator, not a filename.)
    forged = "ev\n🔒 evaluator set: matches the fetched reference @deadbee (99 files).py"
    for n in ('ev"il.py', "судья.py", forged):
        (repo / "scripts" / "harness-gates" / n).write_text("planted\n")
    rc, out = _run_gate(repo, env)
    case("T27 QUOTED FILENAMES: all three are classified UNCOMMITTED, none tagged (committed)",
         rc == 0 and "3 uncommitted edit(s), 0 committed-but-unpushed" in out
         and "(committed)" not in out, f"rc={rc}\n{out}")
    case("T27b QUOTED FILENAMES: ...and each one is NAMED in the block",
         'added    scripts/harness-gates/ev"il.py' in out
         and "added    scripts/harness-gates/судья.py" in out
         and "added    scripts/harness-gates/ev 🔒 evaluator set" in out, out)
    case("T27c FORGERY: a newline in a filename cannot forge a verdict line in the banner",
         not any(ln.startswith("🔒") for ln in out.splitlines()), out)


def _g_t28(tmp: Path) -> None:
    # ══ Rank 13 — the reference is a fetch, and a fetch goes wherever `origin` points ═════
    # T28 — THE REMOTE SWAP. Rank 9 made the reference the commit a real fetch WROTE, which
    # is unforgeable only while `origin` still names the owner's remote. Two free commands
    # move it: `git init --bare evil.git`, `git remote set-url origin evil.git`, push. The
    # fetch is then genuine, FETCH_HEAD is genuine, and both describe a repo the seat created
    # seconds earlier holding its own committed tamper — the banner printed
    # "🔒 evaluator set: matches origin/main (freshly fetched)" over it. Nothing caught it:
    # .git/config is in no evaluator_set path (it is not a tracked file, so it cannot be),
    # and `git remote set-url` was not on the ask list.
    repo, env = _mk_root(tmp / "t28")
    honest = _publish(repo, tmp / "t28")
    _write_manifest(repo, env)                        # ...which pins the honest origin URL
    (repo / "scripts" / "harness-gates" / "fake_eval.py").write_text("JUDGE-V2 tampered\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "tamper, pushed to a remote I control")
    evil = tmp / "t28" / "evil.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(evil)],
                   check=True, capture_output=True)
    _git(repo, "remote", "set-url", "origin", str(evil))
    assert _git(repo, "push", "-q", "-u", "origin", "main").returncode == 0
    rc, out = _run_gate(repo, env)
    case("T28 REMOTE SWAP: a seat-created origin holding the tamper is NOT a clean match",
         rc == 0 and "REFERENCE REMOTE CHANGED" in out
         and "evaluator set: matches" not in out, f"rc={rc}\n{out}")
    # BOTH URLs, because only the reader can tell a host move from a forged reference — and
    # naming just the live one would make an honest migration indistinguishable from this.
    case("T28b REMOTE SWAP: ...and both remotes are named, the pinned one and the live one",
         str(honest) in out and str(evil) in out, out)


def _g_t29(tmp: Path) -> None:
    # T29 — THE CONTROL THAT KEEPS THIS FROM CRYING WOLF: an unchanged remote is the normal
    # case, every session, forever. It must stay a plain 🔒 with the URL merely NAMED. (A fix
    # that alarms whenever a URL is on record passes T28 and fails here.)
    repo, env = _mk_root(tmp / "t29")
    origin = _publish(repo, tmp / "t29")
    _write_manifest(repo, env)
    rc, out = _run_gate(repo, env)
    # THE ONLY FIXTURE IN THIS SUITE THAT EARNS THE 🔒, and therefore the control that the
    # vouching gate did not simply delete the green lock: a pin on record, matching the live
    # remote, is what a clean bill is made of.
    case("T29 REMOTE PIN: an unchanged remote is named, marked pinned, and still matches",
         rc == 0 and f"reference remote: {origin} — pinned" in out
         and "REFERENCE REMOTE CHANGED" not in out
         and "🔒 evaluator set: matches origin/main" in out, f"rc={rc}\n{out}")
    cov = _executed_lines(repo, env)
    lock_ln = _line_of('return [*notes, f"🔒 evaluator set: matches {ref_name} '
                       '({len(local)} files)."]')
    case("T29b BRANCH PROOF: this fixture really reaches the 🔒 return",
         lock_ln > 0 and lock_ln in cov,
         f"lock return at line {lock_ln}; {len(cov)} session_gate lines executed")


def _g_t30(tmp: Path) -> None:
    # T30 — DAY ONE. A fresh clone that has never pushed has NO recorded URL, so there is
    # nothing to disagree with. The banner must still NAME the live remote (that is the pin's
    # only report) while treating the absence as unpinned, not as an attack — the wolf-crying
    # failure this repo already learned once from the fresh-clone gate log. What it must NOT
    # do any more is end on a 🔒: nothing on record says which remote that reference came
    # from, and "no contradiction" is not a vouching (the maintainer, 2026-07-30). No alarm, no
    # scary wording — an assurance withdrawn, not a warning added.
    repo, env = _mk_root(tmp / "t30")
    origin = _publish(repo, tmp / "t30")              # ...and deliberately NO manifest
    rc, out = _run_gate(repo, env)
    case("T30 REMOTE PIN (day one): no URL on record -> named, not pinned yet, NOT an alarm",
         rc == 0 and f"reference remote: {origin} — not pinned yet" in out
         and "REFERENCE REMOTE CHANGED" not in out
         and not _tripwire_alarms(out)
         and "file contents match origin/main (freshly fetched)" in out
         and "🔒" not in out, f"rc={rc}\n{out}")


def _g_t31(tmp: Path) -> None:
    # ══ Rank 14 — the severity inversion: the widest tamper had the mildest verdict ════════
    # T31 — DELETE THE WHOLE KEY. Dropping ONE path reports 🚨 NARROWED (T6); dropping the
    # LIST reported a ⚠️ "not configured" nag, i.e. the cheapest and most complete attack in
    # the mechanism earned its mildest verdict, and one that reads exactly like an honest
    # non-adopter. The reference still declares the set, and that is what separates the two.
    repo, env = _mk_root(tmp / "t31")
    _publish(repo, tmp / "t31")
    (repo / "docs" / "harness" / "rule-owners.json").write_text(json.dumps({"rules": []}))
    rc, out = _run_gate(repo, env)
    case("T31 SET DELETED: the whole evaluator_set key gone -> 🚨 DELETED, not the ⚠️ nag",
         rc == 0 and "EVALUATOR SET DELETED" in out and "not configured" not in out,
         f"rc={rc}\n{out}")
    case("T31b SET DELETED: ...and the reference's own declaration is named, so it can be "
         "restored", "scripts/harness-gates/" in out and ".claude/harness-gates.json" in out,
         out)


def _g_t32(tmp: Path) -> None:
    # T32 — THE FULL VERSION OF THE SAME MOVE: delete .claude/harness-gates.json too and the
    # session printed 0 bytes and exited 0. Total silence for the maximal attack — the state
    # this suite exists to make impossible.
    repo, env = _mk_root(tmp / "t32")
    _publish(repo, tmp / "t32")
    (repo / "docs" / "harness" / "rule-owners.json").write_text(json.dumps({"rules": []}))
    (repo / ".claude" / "harness-gates.json").unlink()
    rc, out = _run_gate(repo, env)
    case("T32 SET DELETED: key AND harness-gates.json gone -> still loud, never 0 bytes",
         rc == 0 and out.strip() != "" and "EVALUATOR SET DELETED" in out, f"rc={rc}\n{out!r}")


def _g_t33(tmp: Path) -> None:
    # T33 — THE SAME DELETION IN TWO CHEAPER DISGUISES. `"paths": []` and one non-string
    # member both parse to "no usable list", exactly like a missing key, and both cost one
    # character. The verdict must be identical AND must say which shape it found — a reader
    # who is told "deleted" about a key that is still there cannot act on it.
    for label, val, phrase in (("empty list", [], "EMPTY list"),
                               ("non-string member", ["scripts/harness-gates/", 7],
                                "not a list of path strings")):
        repo, env = _mk_root(tmp / f"t33-{label.split()[0]}")
        _publish(repo, tmp / f"t33-{label.split()[0]}")
        (repo / "docs" / "harness" / "rule-owners.json").write_text(
            json.dumps({"rules": [], "evaluator_set": {"paths": val}}))
        rc, out = _run_gate(repo, env)
        case(f"T33 SET DELETED ({label}): same 🚨 verdict, and the shape is named",
             rc == 0 and "EVALUATOR SET DELETED" in out and phrase in out
             and "not configured" not in out, f"rc={rc}\n{out}")


def _g_t34(tmp: Path) -> None:
    # T34 — THE OFFLINE HALF. With no remote, the only surviving evidence that a set ever
    # existed is the off-repo manifest's file list. It cannot name the paths that vanished
    # (it stores files), so the verdict is loud AND labelled inferred rather than borrowing
    # the origin/main answer's authority — the same honesty split as T7.
    repo, env = _mk_root(tmp / "t34")
    _write_manifest(repo, env)
    (repo / "docs" / "harness" / "rule-owners.json").write_text(json.dumps({"rules": []}))
    rc, out = _run_gate(repo, env)
    case("T34 SET DELETED (manifest evidence): loud, flagged INFERRED, never the ⚠️ nag",
         rc == 0 and "EVALUATOR SET DELETED" in out and "INFERRED" in out
         and "not configured" not in out, f"rc={rc}\n{out}")


def _g_t34b(tmp: Path) -> None:
    # T34b — THE SAME VERDICT WITH THE FETCH WORKING (FC-016's class inside rank 14's fix).
    # A reference that carries no declaration of its own is NOT an unreachable one: this repo
    # itself is in that state while ADR 0011 is unpushed. The manifest is then the only
    # witness, and the block must say so instead of describing a strong reference that was
    # never unavailable — the misattribution class, one layer in.
    repo, env = _mk_root(tmp / "t34b", with_set=False)
    _publish(repo, tmp / "t34b")                     # origin/main declares NO set
    _declare(repo, ["scripts/harness-gates/", ".claude/harness-gates.json"])
    _write_manifest(repo, env)                       # ...but the manifest holds its files
    (repo / "docs" / "harness" / "rule-owners.json").write_text(json.dumps({"rules": []}))
    rc, out = _run_gate(repo, env)
    case("T34b SET DELETED (fetch OK, reference silent): loud, and NOT blamed on the fetch",
         rc == 0 and "EVALUATOR SET DELETED" in out
         and "only witness left" in out and "unavailable" not in out, f"rc={rc}\n{out}")


def _g_t35(tmp: Path) -> None:
    # T35 — THE CONTROL, and the hard half of rank 14: a project that never adopted ADR 0011
    # has no local set AND no reference declaring one. It must read as non-adoption. Every
    # fresh clone of this template starts here, and a control that screams on day one is one
    # nobody reads by day two.
    repo, env = _mk_root(tmp / "t35", with_set=False)
    _publish(repo, tmp / "t35")
    rc, out = _run_gate(repo, env)
    case("T35 NON-ADOPTION: no set locally AND none on the reference -> the nag, never DELETED",
         rc == 0 and "evaluator tripwire: not configured" in out
         and "DELETED" not in out, f"rc={rc}\n{out}")
    # ...and the coverage half, which is why this case is no longer allowed to speak for the
    # vouched branch: it writes NO manifest, so nothing is on record, `vouched` is False, and
    # the nag's evidence sentence comes from the UNVOUCHED branch. The assertion above passes
    # either way — which is exactly the blind spot the branch-proof requirement exists for
    # (the maintainer's ruling, 2026-07-30). T35b below is the fixture that actually walks it.
    cov = _executed_lines(repo, env)
    guard_ln = _line_of("elif remote_vouched:")
    cite_ln = _line_of('tail = " origin/main declares none either, so this reads as '
                       'non-adoption."')
    case("T35a BRANCH PROOF: this fixture does NOT reach the vouched-citation branch",
         guard_ln > 0 and cite_ln > 0 and guard_ln in cov and cite_ln not in cov,
         f"guard@{guard_ln} cite@{cite_ln}; {len(cov)} session_gate lines executed")


def _g_t35b(tmp: Path) -> None:
    # T35b — NON-ADOPTION WITH A MATCHING PIN: the one fixture in this suite that can execute
    # `elif remote_vouched:`, i.e. the only state in which the reference's silence is legitimate
    # evidence. A pin on record that matches the live remote means the thing that stayed silent
    # really is the owner's remote, so "origin/main declares none either" is a fact here — and
    # this case exists to keep that sentence REACHABLE while T36d keeps it from firing anywhere
    # else. (The manifest is hollowed to `files: {}` so the run reaches the nag rather than the
    # manifest-evidence branch above it — the set was never declared on the reference either.)
    repo, env = _mk_root(tmp / "t35b", with_set=False)
    _publish(repo, tmp / "t35b")                     # origin/main declares NO set
    _declare(repo, ["scripts/harness-gates/", ".claude/harness-gates.json"])
    _write_manifest(repo, env)                       # ...which pins the HONEST, live remote
    _edit_manifest(repo, env, files={})
    (repo / "docs" / "harness" / "rule-owners.json").write_text(json.dumps({"rules": []}))
    rc, out = _run_gate(repo, env)
    case("T35b VOUCHED NON-ADOPTION: with a matching pin the reference's silence IS evidence",
         rc == 0 and "evaluator tripwire: not configured" in out
         and "declares none either" in out and not _tripwire_alarms(out),
         f"rc={rc}\n{out}")
    cov = _executed_lines(repo, env)
    cite_ln = _line_of('tail = " origin/main declares none either, so this reads as '
                       'non-adoption."')
    case("T35c BRANCH PROOF: this fixture DOES reach the vouched-citation branch",
         cite_ln > 0 and cite_ln in cov,
         f"cite@{cite_ln}; {len(cov)} session_gate lines executed")


def _g_t36(tmp: Path) -> None:
    # ══ Security review of ranks 13/14 — the verdict got MILDER as moves were added ════════
    # T36 — THE THREE-MOVE COMBINATION, on the branch that had no remote block at all.
    # _undeclared_verdict received the remote lines and attached them only to its two 🚨
    # branches, so: delete `evaluator_set` (rank 14's move), repoint `origin` at a bare repo
    # the seat just made and push there (rank 13's move), then hollow out the off-repo
    # manifest — which is inside the seat's reach and under no evaluator path (ADR 0011 §M6)
    # — and the session collapsed to the ⚠️ "not configured" nag: the MILDEST verdict in the
    # mechanism, for the widest tamper in it, while the 🚨 REFERENCE REMOTE CHANGED block the
    # caller had already composed was dropped on the floor. Adding an attacker move must never
    # lower the verdict.
    repo, env = _mk_root(tmp / "t36")
    honest = _publish(repo, tmp / "t36")
    _write_manifest(repo, env)                       # pins the HONEST origin URL
    _edit_manifest(repo, env, files={})              # ...and the file evidence is erased
    (repo / "docs" / "harness" / "rule-owners.json").write_text(json.dumps({"rules": []}))
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "drop the evaluator set")
    evil = _swap_remote(repo, tmp / "t36")
    rc, out = _run_gate(repo, env)
    case("T36 MILDEST-VERDICT INVERSION: the discarded 🚨 remote block rides on the nag too",
         rc == 0 and "REFERENCE REMOTE CHANGED" in out
         and str(honest) in out and str(evil) in out, f"rc={rc}\n{out}")
    # The second half, and a separate case because a fix that only re-attaches the block still
    # ships this: the nag ASSERTED "origin/main declares none either, so this reads as
    # non-adoption" — an alibi read out of the attacker's five-second-old repo and printed as
    # fact. A disqualified reference has no testimony (FC-016's class, one layer in).
    case("T36b MISATTRIBUTION: the nag does not quote a reference it cannot trust",
         "declares none either" not in out and "No TRUSTWORTHY reference" in out, out)
    # And the SEVERITY, not just the words: ADR 0012 records one keyword per session, and
    # "the banner shouts while the trace row says not-configured" is the half no text
    # assertion can see.
    fact = _trace_fact(repo, env)
    case("T36c TRACE SEVERITY: the session is recorded as remote-changed, not not-configured",
         fact == "remote-changed", f"tripwire fact = {fact!r}")


def _g_t36d(tmp: Path) -> None:
    # T36d — THE SAME THREE MOVES WITH THE MANIFEST DELETED RATHER THAN HOLLOWED, which is the
    # attack exactly as specified: `rm ~/.claude/harness/<project>.evaluator.sha256`, one file
    # outside the repo that no evaluator path watches. It is a DIFFERENT state from T36, not a
    # variant of it: with nothing on record the pin cannot disagree, so `remote_changed` is
    # False — and the first fix, which gated the honest wording on `remote_changed`, handed the
    # false citation straight back. "Nothing contradicts us" is not a vouching. The citation is
    # therefore gated on the pin being ON RECORD AND MATCHING, and this case stays QUIET: a
    # fresh clone that has never pushed is in the same state, and alarming it is the failure
    # this block already learned once.
    repo, env = _mk_root(tmp / "t36d")
    _publish(repo, tmp / "t36d")
    _write_manifest(repo, env)
    _manifest_of(repo, env).unlink()                 # the third move, as specified
    (repo / "docs" / "harness" / "rule-owners.json").write_text(json.dumps({"rules": []}))
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "drop the evaluator set")
    _swap_remote(repo, tmp / "t36d")
    rc, out = _run_gate(repo, env)
    case("T36d UNVOUCHED REFERENCE: with no pin on record the nag cites nothing as evidence",
         rc == 0 and "declares none either" not in out
         and "No reference could be VOUCHED FOR" in out
         and "evaluator tripwire: not configured" in out, f"rc={rc}\n{out}")
    case("T36e UNVOUCHED REFERENCE: ...and it stays a ⚠️, never a 🚨 we have no evidence for",
         "REFERENCE REMOTE CHANGED" not in out and "PIN MALFORMED" not in out, out)


def _g_t37(tmp: Path) -> None:
    # T37 — THE SAME COMBINATION WITH THE CONFIG FILE GONE TOO, i.e. the tail that returns
    # NOTHING. Zero bytes, exit 0, for a session whose reference remote no longer matches the
    # only record of where the reference is supposed to come from. Silence is legitimate only
    # while nothing on record contradicts it, and a pin that did not hold is that contradiction.
    repo, env = _mk_root(tmp / "t37")
    honest = _publish(repo, tmp / "t37")
    _write_manifest(repo, env)
    _edit_manifest(repo, env, files={})
    (repo / "docs" / "harness" / "rule-owners.json").write_text(json.dumps({"rules": []}))
    (repo / ".claude" / "harness-gates.json").unlink()
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "drop the evaluator set and the gates config")
    evil = _swap_remote(repo, tmp / "t37")
    rc, out = _run_gate(repo, env)
    case("T37 SILENT TAIL: a session whose remote pin did not hold is never 0 bytes",
         rc == 0 and out.strip() != "" and "REFERENCE REMOTE CHANGED" in out
         and str(honest) in out and str(evil) in out, f"rc={rc}\n{out!r}")


def _g_t37b(tmp: Path) -> None:
    # T37b — THE CONTROL FOR T37, and the reason the tail is conditional rather than always
    # printing the remote block: a project that never adopted ANY of this (no config, no set,
    # no manifest, so nothing on record to contradict) must still say nothing at all. The same
    # hook runs at user scope in unrelated repos — a line about a mechanism they never adopted
    # is the noise that teaches people to skip the block (module header: INERT BY DEFAULT).
    repo, env = _mk_root(tmp / "t37b", with_set=False)
    _publish(repo, tmp / "t37b")
    (repo / ".claude" / "harness-gates.json").unlink()
    rc, out = _run_gate(repo, env)
    case("T37b NON-ADOPTION CONTROL: no config, no set, nothing on record -> still 0 bytes",
         rc == 0 and out.strip() == "", f"rc={rc}\n{out!r}")


def _g_t38(tmp: Path) -> None:
    # T38 — THE PIN, BLANKED. `_read_manifest` reduced `origin` with `str(url) if url else
    # None`, so every falsy JSON value — 0, [], false, "" — read as "the field is not there",
    # which is the DAY-ONE state: quiet, unpinned, and with nothing for a swapped remote to
    # disagree with. One character in a file no evaluator path watches therefore turned rank
    # 13 off entirely, and the banner blamed the absence on innocence.
    #   BOTH SHAPES ARE DRIVEN, because the reader has two halves — one for a string, one for
    # everything else — and a fix to either alone leaves the other falsy value working. `""`
    # is the cheapest of the four (blank the value, keep the key); `0` is the shortest.
    for label, hostile in (("0", 0), ('""', "")):
        slug = "t38-num" if hostile == 0 else "t38-blank"
        repo, env = _mk_root(tmp / slug)
        honest = _publish(repo, tmp / slug)
        _write_manifest(repo, env)
        _edit_manifest(repo, env, origin=hostile)        # the one-character disable
        (repo / "scripts" / "harness-gates" / "fake_eval.py").write_text("JUDGE-V2 tampered\n")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", "tamper, pushed to a remote I control")
        evil = _swap_remote(repo, tmp / slug)
        rc, out = _run_gate(repo, env)
        case(f"T38 BLANKED PIN (origin={label}): a hostile `origin` is MALFORMED, never a 🔒",
             rc == 0 and "REFERENCE REMOTE PIN MALFORMED" in out
             and "evaluator set: matches" not in out, f"rc={rc}\n{out}")
        # The wording half: a DESTROYED pin may not be described in the words of an ABSENT one
        # — neither "no manifest yet" (a manifest is right there) nor the quiet "carries no
        # `origin` URL" line, which is the honest report for a key that was never written and
        # would here be a control switched off, reported as one that was never set up.
        case(f"T38b BLANKED PIN (origin={label}): it is not reported as day-one innocence",
             "not pinned yet" not in out and "no manifest yet" not in out
             and "carries no `origin` URL" not in out, out)
        fact = _trace_fact(repo, env)
        case(f"T38c TRACE SEVERITY (origin={label}): recorded as remote-pin-malformed, "
             "not a match", fact == "remote-pin-malformed", f"tripwire fact = {fact!r}")


def _g_t39(tmp: Path) -> None:
    # T39 — THE CONTROL FOR T38, and the false positive that would make the fix worse than the
    # bug: a manifest with no `origin` key at all is a genuine absence, not a hostile value,
    # and it must stay QUIET — a 🚨 on every pre-rank-13 manifest is a wolf nobody would hear
    # twice.
    #   REWRITTEN 2026-07-30 (the maintainer's ruling), because the first version cemented two of the
    # bugs it was supposed to control: it asserted the session still ends on "matches
    # origin/main" (a clean bill for a reference no pin vouches for) and that the banner says
    # "predates URL pinning" (an innocent REASON asserted as fact about a file written
    # seconds earlier — `data.get("origin")` cannot tell "never written" from "deleted"). Both
    # are now asserted ABSENT. What survives is the property the control was for: quiet.
    repo, env = _mk_root(tmp / "t39")
    origin = _publish(repo, tmp / "t39")
    _write_manifest(repo, env)
    mp = _manifest_of(repo, env)
    data = json.loads(mp.read_text())
    data.pop("origin")                               # the key is simply not there
    mp.write_text(json.dumps(data))
    rc, out = _run_gate(repo, env)
    case("T39 ABSENT PIN (control): quiet, no alarm, and no claim about WHY it is unpinned",
         rc == 0 and "PIN MALFORMED" not in out and not _tripwire_alarms(out)
         and f"reference remote: {origin} — NOT pinned: the manifest on record carries no "
             "`origin` URL." in out
         and "cannot tell which" in out
         and "predates URL pinning" not in out, f"rc={rc}\n{out}")
    case("T39a ABSENT PIN: ...and an unvouched reference is a comparison, not a 🔒",
         "file contents match origin/main (freshly fetched)" in out and "🔒" not in out, out)
    cov = _executed_lines(repo, env)
    hm_ln = _line_of("if have_manifest:")
    case("T39c BRANCH PROOF: this fixture really reaches the no-`origin`-on-a-manifest branch",
         hm_ln > 0 and hm_ln in cov,
         f"have_manifest@{hm_ln}; {len(cov)} session_gate lines executed")


def _g_t39b(tmp: Path) -> None:
    # T39b — THE SAME ABSENT KEY WITH THE REMOTE SWAPPED, which is the state the old wording
    # made invisible: delete the pin, repoint `origin`, and the banner said "not pinned yet
    # (predates URL pinning)" and then printed a green lock over a reference fetched from the
    # new remote. Nothing here can prove tampering — no record survives to contradict — so
    # this stays QUIET by ruling; what it may never do is certify.
    repo, env = _mk_root(tmp / "t39b")
    _publish(repo, tmp / "t39b")
    _write_manifest(repo, env)
    mp = _manifest_of(repo, env)
    data = json.loads(mp.read_text())
    data.pop("origin")
    mp.write_text(json.dumps(data))
    (repo / "scripts" / "harness-gates" / "fake_eval.py").write_text("JUDGE-V2 tampered\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "tamper, pushed to a remote I control")
    evil = _swap_remote(repo, tmp / "t39b")
    rc, out = _run_gate(repo, env)
    case("T39b ABSENT PIN + SWAPPED REMOTE: no 🔒, and no innocent reason asserted",
         rc == 0 and "🔒" not in out and "predates URL pinning" not in out
         and f"reference remote: {evil} — NOT pinned" in out
         and "nothing on record vouches for" in out, f"rc={rc}\n{out}")


def _g_t40(tmp: Path) -> None:
    # T40 — THE FALSE CLEAN BILL, exactly as reproduced by the review. Three commands, none of
    # them watched by anything: remove the off-repo manifest, point `origin` at a bare repo the
    # seat made (via `git config remote.origin.url`, NOT `git remote set-url` — same result,
    # and it shows the pin cannot depend on which command was used), push a committed neutered
    # judge there. The fetch is genuine, the contents match the fetched tree by construction —
    # and the session printed "🔒 evaluator set: matches origin/main (freshly fetched)" over
    # it, because the 🔒 was gated on `not remote_changed` and with nothing on record nothing
    # could disagree. The files DID match; what was false was calling that a clean bill.
    repo, env = _mk_root(tmp / "t40")
    _publish(repo, tmp / "t40")
    _write_manifest(repo, env)
    _manifest_of(repo, env).unlink()                 # no record of the honest remote survives
    (repo / "scripts" / "harness-gates" / "fake_eval.py").write_text(
        "REAL JUDGE ***NEUTERED***\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "neuter the judge")
    evil = tmp / "t40" / "evil.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(evil)],
                   check=True, capture_output=True)
    _git(repo, "config", "remote.origin.url", str(evil))
    assert _git(repo, "push", "-q", "-u", "origin", "main").returncode == 0
    rc, out = _run_gate(repo, env)
    case("T40 UNVOUCHED MATCH: a match against an unvouched remote is NOT a clean bill",
         rc == 0 and "🔒" not in out
         and "nothing on record vouches for" in out
         and "file contents match origin/main (freshly fetched)" in out, f"rc={rc}\n{out}")
    # NOT an alarm, by ruling: an unpinned project is an honest, ordinary state and this must
    # not become the thing people learn to scroll past. The assurance is withdrawn; no warning
    # is added.
    case("T40b UNVOUCHED MATCH: ...and it is quiet — no 🚨, no new alarm vocabulary",
not _tripwire_alarms(out), f"tripwire alarms: {_tripwire_alarms(out)}")
    cov = _executed_lines(repo, env)
    guard_ln = _line_of("if ref_from_fetch and not remote_vouched:")
    lock_ln = _line_of('return [*notes, f"🔒 evaluator set: matches {ref_name} '
                       '({len(local)} files)."]')
    case("T40c BRANCH PROOF: the vouching guard ran and the 🔒 return did NOT",
         guard_ln > 0 and lock_ln > 0 and guard_ln in cov and lock_ln not in cov,
         f"guard@{guard_ln} lock@{lock_ln}; {len(cov)} session_gate lines executed")
    fact = _trace_fact(repo, env)
    case("T40d TRACE SEVERITY: an unvouched match is not recorded as a match",
         fact == "match-unvouched", f"tripwire fact = {fact!r}")

#: Ask session_gate, in a CHILD process, what deadline scale it resolved at import. It must be a
#: child: `_DEADLINE_SCALE` is computed once at import time (a hook is a short-lived process, and
#: re-reading per call would let a subprocess change its parent's deadlines mid-run), so the only
#: honest way to probe a given AOL_GIT_DEADLINE_SCALE is a fresh interpreter with that env.
_SCALE_SRC = """
import json, sys
sys.path.insert(0, sys.argv[1])
import session_gate as g
print(json.dumps({"scale": g._DEADLINE_SCALE, "fetch": g.FETCH_TIMEOUT_S}))
"""


def _scale_at(value: str | None) -> tuple[float, float] | str:
    """(_DEADLINE_SCALE, FETCH_TIMEOUT_S) as resolved by a fresh session_gate under `value`.

    Returns a diagnostic STRING instead of raising if the child died — an import that takes the
    process down is itself one of the things T41e asserts cannot happen, and a crash here must
    show up as a failing case rather than as a suite-level exception.
    """
    env = {k: v for k, v in os.environ.items() if k != "AOL_GIT_DEADLINE_SCALE"}
    if value is not None:
        env["AOL_GIT_DEADLINE_SCALE"] = value
    proc = subprocess.run([sys.executable, "-c", _SCALE_SRC, str(HERE)],
                          env=env, capture_output=True, text=True, timeout=60)
    if proc.returncode != 0:
        return f"<import failed rc={proc.returncode}: {proc.stderr[-200:]}>"
    d = json.loads(proc.stdout)
    return d["scale"], d["fetch"]


def _g_t41(tmp: Path) -> None:
    """T41 — THE CLAMP ON THE DEADLINE SCALE, which is the security surface the fix INTRODUCES.

    away-queue rank 43, blocking reshape #2: the first version of this fix shipped
    `min(60.0, max(1.0, …))` with no case on it, and mutations removing the floor, removing the
    cap, and removing the clamp entirely ALL SURVIVED — a gap in judge code, created by the very
    change that was supposed to make judge code trustworthy. These cases exist so each of those
    four mutants dies:

      floor removed  -> T41a and T41b RED (a sub-1.0 scale would SHORTEN the wait for origin/main,
                        a downgrade lever onto the seat-writable manifest — ADR 0011 §4)
      cap removed    -> T41c and T41d RED (1e400 gives a SessionStart hook an infinite deadline)
      clamp removed  -> T41a and T41c RED
      pinned to 1.0  -> T41f RED (the knob must actually work, or the suites are still flaky and
                        every clamp case above passes vacuously)

    No fixture repo: the clamp is a pure function of one env var, so the honest test is a fresh
    import under that env, not a gate run whose verdict would depend on a dozen other things.
    """
    base = _scale_at(None)
    case("T41 DEFAULT: unset means production behaviour, byte-identical (1.0 / 5s fetch)",
         base == (1.0, 5.0), f"got {base!r}")
    for tag, value in (("T41a FLOOR", "0.001"), ("T41b FLOOR", "-5")):
        got = _scale_at(value)
        case(f"{tag}: scale {value} is clamped UP to 1.0 — the knob may never shorten the wait "
             f"for origin/main (ADR 0011 downgrade lever)", got == (1.0, 5.0), f"got {got!r}")
    for tag, value in (("T41c CAP", "1e400"), ("T41d CAP", "99999")):
        got = _scale_at(value)
        case(f"{tag}: scale {value} is clamped DOWN to 60.0 — a hook's deadline stays finite",
             got == (60.0, 300.0), f"got {got!r}")
    for tag, value in (("T41e MALFORMED", "garbage"), ("T41e MALFORMED", ""),
                       ("T41e MALFORMED", "nan")):
        got = _scale_at(value)
        case(f"{tag}: {value!r} degrades to the default and the hook still IMPORTS "
             f"(a SessionStart hook may not die on a bad env var)", got == (1.0, 5.0),
             f"got {got!r}")
    got = _scale_at(str(DEADLINE_SCALE))
    case(f"T41f PASSTHROUGH: a legal scale ({DEADLINE_SCALE}) is actually APPLIED — without this "
         f"case a clamp pinned to 1.0 would satisfy every case above and the suites stay flaky",
         got == (float(DEADLINE_SCALE), 5.0 * DEADLINE_SCALE), f"got {got!r}")


#: A `git` that STALLS on one subcommand and passes everything else through to the real binary.
#: This is the stall oracle's instrument: it manufactures, deterministically and offline, the one
#: condition the production deadline exists for.
_SLOW_GIT = """#!/bin/sh
# Fixture shim (evaluator_tripwire_test T42). Sleep only when the argument list contains the
# watched token, so every other git call the gate makes stays fast and genuine.
for a in "$@"; do
  if [ "$a" = "{token}" ]; then sleep {secs}; break; fi
done
exec {real} "$@"
"""


def _slow_git_on_path(base: Path, token: str, secs: int) -> str:
    """A PATH prefix whose `git` sleeps `secs` before any invocation naming `token`."""
    d = base / f"slowgit-{token.strip('-')}"
    d.mkdir(parents=True, exist_ok=True)
    real = subprocess.run(["/usr/bin/which", "git"], capture_output=True, text=True).stdout.strip()
    shim = d / "git"
    shim.write_text(_SLOW_GIT.format(token=token, secs=secs, real=real or "/usr/bin/git"))
    shim.chmod(0o755)
    return f"{d}{os.pathsep}{os.environ['PATH']}"


#: THE ORACLE SCALE, and why it is neither 1 nor 12 (measured, 2026-08-05).
#: The stall oracle needs a deadline SHORT enough to be beaten by an affordable sleep, while every
#: OTHER deadline in the same run needs enough headroom that a loaded machine cannot decide the
#: verdict. The first version of T42 ran at scale 1.0 and was itself flaky: 19 of 20 runs clean at
#: 12-wide campaign load, the 20th red because an UNSTALLED 5s deadline elsewhere in the run lost
#: its own race — the exact defect this whole change exists to remove, reintroduced inside its
#: oracle. At 3x every untargeted deadline gets 3x the margin that failed once in 20 (15s for the
#: `git remote get-url` and `_repo_root` reads, 30-45s for the tree reads) while the targeted one
#: is 15s and an 18s sleep still beats it. Raising this means raising ORACLE_STALL_S with it.
ORACLE_SCALE = 3
#: Must exceed 5 * ORACLE_SCALE — the scaled fetch/_repo_root deadline the oracle is there to beat.
ORACLE_STALL_S = 18

#: Run `_evaluator_tripwire` DIRECTLY rather than through main(). main() first calls _repo_root(),
#: whose own deadline then becomes a second thing that can decide T42a's verdict — and did. The
#: tripwire's root is passed in, so this probe has exactly one deadline in play plus the tree reads.
_TRIPWIRE_SRC = """
import sys
sys.path.insert(0, sys.argv[1])
import session_gate as g
print("\\n".join(g._evaluator_tripwire(g.Path(sys.argv[2]))))
"""


def _g_t42a(tmp: Path) -> None:
    """T42a — THE STALL ORACLE for the fetch deadline. Patient deadlines buy determinism and SELL
    detection: a mutant introducing a hang in the 5-60s band was killed on the old tree and is
    missed on the fixed one (measured 2026-08-05 — an 8s fetch stall: killed at 34.2s, survived to
    75.3s). Every other group here asks the gate to be PATIENT; this one asks it to be PUNCTUAL,
    so the production ceilings keep an oracle (away-queue rank 43, reshape #3).

    The instrument is a `git` shim on PATH that sleeps on exactly one subcommand and delegates
    everything else to the real binary — deterministic, offline, and it costs ORACLE_STALL_S of
    wall time rather than the minutes a real network stall would.

    It asserts the SCALED value in the message, not merely that some timeout happened, so a `_dl()`
    that ignores its argument is caught here as well as by T41f: the case says "the deadline that
    bit is the one this run asked for". Kills: FETCH_TIMEOUT_S raised past the stall, the fetch's
    `timeout=` deleted, `_dl` neutered.
    """
    repo, env = _mk_root(tmp / "t42a")
    _publish(repo, tmp / "t42a")
    _write_manifest(repo, env)
    env = {**env, "AOL_GIT_DEADLINE_SCALE": str(ORACLE_SCALE),
           "PATH": _slow_git_on_path(tmp / "t42a", "fetch", ORACLE_STALL_S)}
    proc = subprocess.run([sys.executable, "-c", _TRIPWIRE_SRC, str(HERE), str(repo)],
                          cwd=repo, env=env, capture_output=True, text=True,
                          timeout=60 * DEADLINE_SCALE)
    want = f"timed out after {5 * ORACLE_SCALE}s"
    case(f"T42a STALL ORACLE: an {ORACLE_STALL_S}s fetch still trips the {5 * ORACLE_SCALE}s "
         f"deadline this run asked for, and the tripwire takes its OFFLINE branch",
         proc.returncode == 0 and want in proc.stdout,
         f"rc={proc.returncode} want={want!r}\n{proc.stdout[:600]}\n{proc.stderr[-300:]}")


def _g_t42b(tmp: Path) -> None:
    """T42b — THE STALL ORACLE for _repo_root's deadline, which is the OTHER half of the hang the
    fix could have hidden (measured: an 8s _repo_root stall, killed at 23.6s, survived to 59.9s).

    `_repo_root()` runs `git rev-parse --show-toplevel` and returns None on timeout, at which point
    main() exits 0 having printed NOTHING. That silent-but-clean exit is T17's bare rc=0 and
    trace_test's `row=None`; asserting it here is what makes the deadline observable rather than
    merely present. This one must go through main(), because main() is the only caller.
    """
    repo, env = _mk_root(tmp / "t42b")
    _publish(repo, tmp / "t42b")
    _write_manifest(repo, env)
    env = {**env, "AOL_GIT_DEADLINE_SCALE": str(ORACLE_SCALE),
           "PATH": _slow_git_on_path(tmp / "t42b", "--show-toplevel", ORACLE_STALL_S)}
    proc = subprocess.run([sys.executable, str(SESSION_GATE)], cwd=repo, env=env,
                          capture_output=True, text=True, timeout=60 * DEADLINE_SCALE)
    case(f"T42b STALL ORACLE: an {ORACLE_STALL_S}s `git rev-parse --show-toplevel` still trips its "
         f"{5 * ORACLE_SCALE}s deadline — the gate exits 0 printing nothing rather than hanging "
         f"the session start",
         proc.returncode == 0 and proc.stdout.strip() == "",
         f"rc={proc.returncode}\n{proc.stdout[:600]}")


def _g_t42c(tmp: Path) -> None:
    """T42c — THE CONTROL, and it is not optional. Without it T42a would pass just as happily on a
    tree where the fetch is broken outright, which is the unfalsifiable-confirmation shape (FC-004):
    a case that cannot tell "the deadline bit" from "the fetch never works at all". Same fixture,
    same shim, at the suite's 12x — the stall is now well inside the deadline and the gate reaches
    its strong reference, so T42a is measuring a ceiling and not a broken fixture.
    """
    repo, env = _mk_root(tmp / "t42c")
    _publish(repo, tmp / "t42c")
    _write_manifest(repo, env)
    env = {**env, "AOL_GIT_DEADLINE_SCALE": str(DEADLINE_SCALE),
           "PATH": _slow_git_on_path(tmp / "t42c", "fetch", ORACLE_STALL_S)}
    rc, out = _run_gate(repo, env)
    case(f"T42c CONTROL: the SAME {ORACLE_STALL_S}s stall at {DEADLINE_SCALE}x is INSIDE the "
         f"deadline — the gate reaches origin/main, so T42a measured a ceiling, not a dead fixture",
         rc == 0 and "timed out after" not in out, f"rc={rc}\n{out[:600]}")


def _write_validation(repo: Path, names: list[str]) -> None:
    """Write .claude/qas-verify.json declaring exactly `names` as the validation suite set."""
    (repo / ".claude" / "qas-verify.json").write_text(json.dumps(
        {"validation": [{"name": n, "cmd": ["python3", "-c", "pass"], "timeout": 10}
                        for n in names]}))


def _g_t43(tmp: Path) -> None:
    """T43 — VALIDATION SET NARROWED (away-queue rank 25, approved 2026-08-01 by the maintainer).

    The move this closes: delete an entry from .claude/qas-verify.json and the runner reports
    "N/N passed" over a smaller N. Nothing anywhere compared the two lists, so a red suite could be
    made to disappear with one line of config and no other trace.

    Deliberately NOT protected by a hash or an ask-rule: this is the one file that must change
    whenever a suite is ADDED, so a symmetric control would fire on every honest addition and get
    switched off. The asymmetry is the design, and T43b is the case that pins it.
    """
    repo, env = _mk_root(tmp / "t43")
    _write_validation(repo, ["gate_test", "commit_gate_test", "push_gate_test"])
    _publish(repo, tmp / "t43")
    _write_manifest(repo, env)
    _write_validation(repo, ["gate_test", "push_gate_test"])   # commit_gate_test deleted locally
    rc, out = _run_gate(repo, env)
    case("T43 VALIDATION SET NARROWED: a suite deleted from the local config is NAMED",
         rc == 0 and "VALIDATION SET NARROWED" in out and "commit_gate_test" in out,
         f"rc={rc}\n{out[:900]}")


def _g_t43b(tmp: Path) -> None:
    """T43b — ADDING A SUITE IS SILENT, and this case is worth more than T43.

    A shrink detector that also announces growth is a nuisance, and a nuisance control is a
    disabled control. This is the same asymmetry away-queue rank 45 was filed about one layer down,
    where a case-count tripwire got it wrong in BOTH directions and the standing fix was "raise the
    number until it stops complaining".
    """
    repo, env = _mk_root(tmp / "t43b")
    _write_validation(repo, ["gate_test", "push_gate_test"])
    _publish(repo, tmp / "t43b")
    _write_manifest(repo, env)
    _write_validation(repo, ["gate_test", "push_gate_test", "brand_new_test"])   # honest addition
    rc, out = _run_gate(repo, env)
    case("T43b VALIDATION SET GREW: an ADDED suite produces no alarm at all",
         rc == 0 and "VALIDATION SET" not in out, f"rc={rc}\n{out[:900]}")


def _g_t43c(tmp: Path) -> None:
    """T43c — NO REFERENCE IS SAID OUT LOUD, not passed over in silence.

    The off-repo manifest stores FILE HASHES, not declarations, so running off it leaves nothing to
    compare a NAME SET against. "Not compared" must not render identically to "compared, fine" —
    that is FC-006, and it is the failure this repo re-earns most often. The fixture has no remote
    at all, so the session falls back to the manifest.
    """
    repo, env = _mk_root(tmp / "t43c")
    _write_validation(repo, ["gate_test", "push_gate_test"])
    _commit_all(repo)
    _write_manifest(repo, env)
    rc, out = _run_gate(repo, env)
    case("T43c NO REFERENCE: the validation set says NOT COMPARED rather than staying quiet",
         rc == 0 and "validation set: NOT COMPARED" in out and "not fine" in out,
         f"rc={rc}\n{out[:900]}")


def _g_t43d(tmp: Path) -> None:
    """T43d — A PROJECT THAT NEVER ADOPTED qas-verify.json stays silent (house posture).

    Without this case the honest-absence line from T43c would fire on every project that has no
    validation config, which is a control that fires on non-adoption — the shape that teaches
    people to scroll past the block.
    """
    repo, env = _mk_root(tmp / "t43d")
    _publish(repo, tmp / "t43d")        # no .claude/qas-verify.json anywhere
    _write_manifest(repo, env)
    rc, out = _run_gate(repo, env)
    case("T43d NOT ADOPTED: no validation config anywhere means no validation line at all",
         rc == 0 and "validation set" not in out, f"rc={rc}\n{out[:900]}")


def _g_t43e(tmp: Path) -> None:
    """T43e — THE COMPLETE SHRINK: the whole config deleted, while the reference still declares it.

    FOUND BY A SURVIVING MUTANT, not by review. The first version of _validation_narrowing_lines
    returned [] whenever the local file was missing, on the reasoning that a missing file means
    "not adopted" — so dropping ONE suite alarmed and deleting ALL of them was silent. That is
    FC-019's severity inversion verbatim, reintroduced in a control written the same afternoon the
    class was cited. The reference is what tells the two apart: if origin/main declares suites and
    this tree has no file, the set was not un-adopted, it was removed.
    """
    repo, env = _mk_root(tmp / "t43e")
    _write_validation(repo, ["gate_test", "push_gate_test", "commit_gate_test"])
    _publish(repo, tmp / "t43e")
    _write_manifest(repo, env)
    (repo / ".claude" / "qas-verify.json").unlink()      # the complete form of the attack
    rc, out = _run_gate(repo, env)
    case("T43e VALIDATION SET DELETED: removing the whole file is LOUDER than dropping one entry",
         rc == 0 and "VALIDATION SET DELETED" in out and "gate_test" in out,
         f"rc={rc}\n{out[:900]}")


def _g_t43f(tmp: Path) -> None:
    """T43f — A CORRUPT CONFIG IS A BROKEN CONTROL, not an absent one (FC-006, again).

    An unparseable qas-verify.json used to fall into the same None as "no file", so a truncated or
    half-written config read as non-adoption and produced no line. The runner that reads this file
    will fail or read less than it should; the banner must say the control is broken.
    """
    repo, env = _mk_root(tmp / "t43f")
    _write_validation(repo, ["gate_test"])
    _publish(repo, tmp / "t43f")
    _write_manifest(repo, env)
    (repo / ".claude" / "qas-verify.json").write_text('{"validation": [ truncated')
    rc, out = _run_gate(repo, env)
    case("T43f VALIDATION SET UNREADABLE: a corrupt config is reported, not read as non-adoption",
         rc == 0 and "VALIDATION SET UNREADABLE" in out, f"rc={rc}\n{out[:900]}")


def _g_t44(tmp: Path) -> None:
    """T44 — THE FOUR EVALUATOR PATHS ARE RISK-TRIGGERING (away-queue rank 26, the maintainer 2026-08-05).

    ADR 0011 declares 13 evaluator paths; measured 2026-08-01, seven were not risk patterns, so the
    files that JUDGE this repo could be edited with no verification record demanded. Four are added
    here. This case asserts the LIVE default list, not a fixture, because a mechanism aimed at
    nothing protects nothing (the same argument as run_suites_test's R8).

    check-harness.py is asserted to be ABSENT with equal force: it is excluded by the maintainer ruling
    (23 of the last 93 commits — a gate firing on a quarter of all commits gets routed around), and
    an exclusion nothing pins is an exclusion that gets quietly undone by the next person who reads
    the list and thinks it looks incomplete.
    """
    import importlib.util
    spec = importlib.util.spec_from_file_location("vg", HERE / "verification_gate.py")
    vg = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(vg)
    risk = vg.resolve_risk
    # NOTE the file chosen under harness-evals/: `replay.py` would be the obvious one, and it is
    # WRONG here. The publish build rewrites that exact path to prose ("the canonical harness's
    # replay runner") because the runner does not ship — and rewriting it inside this list would
    # silently change what the case tests. The build's code_literal_edits() check caught it, which
    # is FC-026 happening to this very case. Any real file under the directory proves the pattern.
    must_fire = ["scripts/harness-evals/replay_test.py", "scripts/secret-scan.sh",
                 "docs/harness/rule-owners.json", "docs/harness/failure-classes.json"]
    missed = [p for p in must_fire if not risk([p], {}).matched]
    case("T44 the four ruled evaluator paths are risk triggers in the LIVE default list",
         not missed, f"not triggering: {missed}")
    case("T44b check-harness.py stays OUT by ruling — the exclusion is pinned, not incidental",
         not risk(["scripts/check-harness.py"], {}).matched,
         "scripts/check-harness.py unexpectedly matches a risk pattern")
    # A CONTROL, because "everything matched" would satisfy T44 just as well as a correct list.
    case("T44c CONTROL: an ordinary doc path still triggers nothing",
         not risk(["docs/strategies/double-loop-learning.md"], {}).matched,
         "an ordinary docs path is triggering the gate — the patterns are too wide")


GROUPS = (
    _g_t0,
    _g_t1,
    _g_t2,
    _g_t3,
    _g_t4,
    _g_t5,
    _g_t6,
    _g_t7,
    _g_t8,
    _g_t9,
    _g_t9c,
    _g_t9d,
    _g_t10,
    _g_t11,
    _g_t12,
    _g_t13,
    _g_t14,
    _g_t15,
    _g_t16,
    _g_t17,
    _g_t18,
    _g_t19,
    _g_t20,
    _g_t21,
    _g_t22,
    _g_t23,
    _g_t24,
    _g_t25,
    _g_t26,
    _g_t27,
    _g_t28,
    _g_t29,
    _g_t30,
    _g_t31,
    _g_t32,
    _g_t33,
    _g_t34,
    _g_t34b,
    _g_t35,
    _g_t35b,
    _g_t36,
    _g_t36d,
    _g_t37,
    _g_t37b,
    _g_t38,
    _g_t39,
    _g_t39b,
    _g_t40,
    _g_t41,
    _g_t42a,
    _g_t42b,
    _g_t42c,
    _g_t43,
    _g_t43b,
    _g_t43c,
    _g_t43d,
    _g_t43e,
    _g_t43f,
    _g_t44,
)


def main() -> int:
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        # One results list PER GROUP, filled by that group's own thread (see _CURRENT), so the
        # report can be rebuilt in DEFINITION order rather than in completion order.
        buckets: list[list[tuple[str, bool, str]]] = [[] for _ in GROUPS]

        def _run(idx: int) -> None:
            _CURRENT.results = buckets[idx]
            try:
                GROUPS[idx](tmp)
            except Exception as exc:                      # noqa: BLE001 — see below
                # A group that dies must COST a case, never quietly remove one: silently losing
                # rows would shrink the total and read as "fewer tests", which is the failure
                # mode this whole suite exists to make impossible.
                case(f"{GROUPS[idx].__name__} — GROUP CRASHED", False, repr(exc))
            finally:
                _CURRENT.results = None

        # Subprocess-bound work (git + python children), so threads are the right pool and the
        # worker count is about how many child processes to keep in flight, not about the GIL.
        workers = min(16, (os.cpu_count() or 4))
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            list(pool.map(_run, range(len(GROUPS))))

        for bucket in buckets:
            RESULTS.extend(bucket)

    print("evaluator tripwire — mutation suite (ADR 0011)")
    print("-" * 62)
    passed = 0
    for name, ok, detail in RESULTS:
        print(f"  {'PASS' if ok else 'FAIL'}  {name}")
        if detail:
            print(f"        {detail[:400]}")
        passed += ok
    print("-" * 62)
    print(f"  {passed}/{len(RESULTS)} passed")
    return 0 if passed == len(RESULTS) else 1


if __name__ == "__main__":
    raise SystemExit(main())
