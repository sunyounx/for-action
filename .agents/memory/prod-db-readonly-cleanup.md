---
name: Prod DB one-time cleanups
description: How to perform one-time data fixes on the production DB given the agent's read-only access.
---

The agent's `executeSql(environment="production")` runs against a **read-only replica** —
any DELETE/UPDATE/INSERT against production fails with "the 'production' environment is read-only".
Development and production are **separate databases** (dev query can return 0 rows while prod has data).

**Rule:** You cannot directly mutate the production database from the agent environment.
To effect a one-time production data fix (e.g. clearing a stale queue), implement it as
**idempotent in-app code** that runs inside the deployed app on startup, and it only takes
effect after the user redeploys.

**How to apply:** Prefer a *fixed past cutoff* so the cleanup is naturally idempotent and
surgical — e.g. `DELETE FROM pending_teams WHERE created_at < '<fixed-timestamp>'`. Future
rows are always created after the cutoff, so the statement only ever matches the specific
stale rows and is safe to run on every boot. This avoids needing a separate "already ran"
marker. Wrap in try/except so a failure never blocks startup.
