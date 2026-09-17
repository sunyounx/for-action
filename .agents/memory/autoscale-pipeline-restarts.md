---
name: Autoscale kills night pipeline
description: Why the 11:00 KST Teams send can be 0건 and the deployment-target fix
---
Long-running scheduled computation needs an always-on deployment. Still, VM deployment does not prove the app or scheduler is healthy.

**Why:** An instance restart during computation and a later zero-send log were observed in July 2026. In September 2026, text-extraction progress stopped even after VM conversion. Do not attribute every missing send to Autoscale.

**How to apply:** Query current deployment metadata and date-scoped logs. Separate computation, queue creation, webhook acceptance, and actual Teams delivery. An empty queue does not prove non-delivery: successful sends are removed. Buffered legacy stdout timestamps may be misleading.
