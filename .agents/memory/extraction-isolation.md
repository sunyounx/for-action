---
name: Extraction isolation
description: Why media extraction uses disposable processes and explicit degraded-result warnings
---

Keep native OCR/media work behind a killable process boundary, with low concurrency. Do not replace it with thread-only timeouts.

**Why:** September 2026 production runs repeatedly stopped reporting progress during text extraction, including on VM. The precise native call was not observable. Thread cancellation cannot stop blocked native work, and multiple OCR instances increase memory pressure. A pipeline deadline must remain active while stdout is silent or unterminated.

**How to apply:** Test silent hangs, partial output, worker crashes, descendant cleanup, and subsequent work continuing. Preserve available source captions. Log incomplete extraction (`extraction_warning`) but do not put it in the Teams card — the user asked (2026-09-29) that the warning never be sent. Keep operational tests separate from real Teams/Sheets writes.