# Security policy

## Reporting

If you find a vulnerability — for example, a way to make the verification gate pass a change it should
block — please **open a GitHub security advisory** (Security → Report a vulnerability) rather than a
public issue, so it can be fixed before it's broadly known. Thank you.

## Scope and honest posture

Coniunctio's hooks are a **process seatbelt**, not a containment boundary. Read these limits before
relying on them:

- **The verification gate fails open, loud.** By design, an internal error in the gate WARNS and
  ALLOWS the commit (a watchdog surfaces it) rather than locking you out. Set `"fail_closed": true` in
  `.claude/harness-gates.json` if you want block-on-error.
- **Commit detection is hardened** against alias / quote-split / simple-variable evasion, but the
  honest residual is documented in the code: constructs only a shell can evaluate (command
  substitution, `eval`, arbitrary-shell aliases) are out of scope. The gate stops an *accidental*
  skip; it is not a barrier against an actor deliberately obfuscating to evade its own gate.
- **v1 accepts the presence of a well-formed verification record**; it does not yet bind the record to
  the specific diff. Treat "a record exists" as weaker than "this diff was verified" until that lands.

## Secrets

This repository contains no secrets and none should ever be committed to it. The `.gitignore` excludes
common secret paths; if you add a tool that reads credentials, keep the values outside the repo.
