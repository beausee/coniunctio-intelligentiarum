---
name: blameless-postmortem-to-capa
trigger: A failure just happened and you want it to not recur — as a class, not just this instance.
family: diagnose
maturity: proven
---

**What it is** — Analyse without blame (focus on the system that *enabled* it, not the culprit), find
root cause, then install BOTH a corrective fix (this instance) and a preventive control (the class).
RCA feeds CAPA — Corrective **and Preventive** Action. (Google SRE blameless post-mortem; quality
engineering.)

**When to reach for it** — Any incident or defect worth learning from; "why did this get through?"

**How to run it** — (1) assume good intent; look for the system gap, not the person; (2) RCA to the
governing cause (5 Whys / fishbone); (3) corrective action (fix now) + preventive action (make the
class impossible or its absence visible); (4) verify the preventive control actually fires.

**When it MISLEADS** — Symptomatic fixes that look systemic. Separate *mitigative* from *preventive*
explicitly, or you'll ship the band-aid and call it done.

**Evidence log**
- 2026-07-24 — the self-oracle failure was post-mortemed (written by the seat that caused it, read
  sceptically) → preventive hooks, not a reprimand.
  ↳ links: [[double-loop-learning]] · [[poka-yoke-forcing-function]]
