---
name: Autoscale kills night pipeline
description: Why the 11:00 KST Teams send can be 0건 and the deployment-target fix
---
Rule: this app's daily flow is 01:00 KST compute (1–4h subprocess, defer-queues cards) → 11:00 KST flush. On an autoscale deployment, the platform can recycle the instance at any idle moment, killing the compute subprocess mid-run; the 11:00 job then flushes 0건 and NO brand gets cards that day.

**Why:** Observed 2026-07-29: instance restarted at 01:24 KST during labs text-extraction step; 11:00 send logged "0건". Prior days worked only by luck.

**How to apply:** Deployment target must be `vm` (configured 2026-07-29; takes effect on republish). If sends are missing again, first check deployment logs for a worker restart during the 01:00–05:00 KST window before suspecting brand config. Note: gunicorn stdout print() lines are buffered — flush logs can appear hours late at instance shutdown, so timestamps of "[Teams flush]" lines can mislead.
