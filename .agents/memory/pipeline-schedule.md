---
name: Pipeline schedule & Teams send
description: Why the daily calc and Teams send are split across times, and the safeguards that keep sends from being dropped.
---

The daily pipeline is split into two scheduled stages (server.py `_ensure_scheduler`):
- **01:00 KST** `_daily_job(defer=True)` — heavy calculation (can run 1~4h). With `TEAMS_DEFER=1`
  it only **queues** Teams payloads into the `pending_teams` DB table; it does not send.
- **11:00 KST** `_send_job` → `flush_pending_teams()` — flushes the queue to Teams at a fixed time.
- **00:50 KST** token refresh runs *before* the 01:00 calc so the pipeline always has a fresh token.

**Why calc moved 06:00 → 01:00:** the 5~6h calc used to overlap the 11:00 send and saturated
the scheduler, so `_send_job` hit APScheduler **misfire** (default grace 1s) and was dropped with
no retry — causing whole-day send misses. Moving calc to 01:00 leaves the scheduler idle at 11:00.

**Why `_send_job` has `misfire_grace_time=3600, coalesce=True`:** safety net so a brief delay at
11:00 still fires within the grace window, and any missed runs coalesce into a single send (no dupes).

**Defer queue duplicate-safety:** `flush_pending_teams` claims rows one at a time with
`FOR UPDATE SKIP LOCKED` (pending → sending), so concurrent flushes never double-send the same card.
