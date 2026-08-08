# /librarian-drain — empty the elevation queues, on purpose

*Grafted from the orchestration proving project, 2026-08-07 (its lesson-propagation ADR).*

The manual first increment of the lesson-propagation mechanism. The rank-9 evidence: queues get
specified, filled, and never drained — so this command IS the drain, and `check-harness.py`'s
14-day alarm is what makes forgetting it loud. Cadence automation comes only after ADR 0009's
unattended gates pass on this exact procedure; until then a human invokes it.

## What a drain does, in order

1. **Inventory (read-only — a visiting seat never writes another project's tree).** For each
   consumer project the mailbox or consumer list names: read its elevation queue — the file the
   propagation alarm watches (or
   equivalent backport-candidates doc) and its newly curated notes/atoms since the last drain.
   A visiting seat READS; it never writes another project's tree.
2. **Sort by the mechanism/values line.** MECHANISM candidates → prepare as template UP-sync payloads
   (diff + adoption note, staged in THIS repo / the template repo only). VALUES stay behind —
   name them in the digest as "seen, not taken" so the owner knows they exist.
3. **Commons candidates** (durable, model-agnostic lessons) → write as candidate notes into the
   vault `Quarantine/` (format per the vault-root contract; deploy a copy of it at the vault
   root). Promotion stays the owner's
   `mv` — a drain proposes, never promotes.
4. **One digest to the owner's action surface**: what moved, what was
   declined and why, what waits on him. One entry, not one per item.
5. **Mark the source items** — mail each consumer (cross-project mailbox) naming what was taken
   UP so their queue rows can be moved to "Elevated (done)" by their own seat next session;
   never edit their files yourself.

## Hard lines (unchanged by this command)

No writes in consumer repos · values never travel (mechanism/values split) · commons writes land
in Quarantine only · public releases stay behind the publication gate · every decline is recorded,
because a silent skip re-creates the stall this mechanism exists to end.
