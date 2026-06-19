---
name: review_expressions_in_instagram flag
description: How flagged brands merge review expressions into the Instagram card, and a data-gap gotcha.
---

# review_expressions_in_instagram (per-brand flag)

When a `PIPELINE_BRANDS_JSON` brand sets `review_expressions_in_instagram: true` (and has a sheet URL),
the pipeline extracts the TOP 5 review "인상적인 표현" for the `date_offset` day and merges them into
that brand's Instagram Adaptive Card as ONE combined Teams message. The flagged brand then early-returns,
skipping BOTH the full review report pipeline AND the instagram-only notify path. `houseofb` uses this.

**Why:** Stakeholders wanted a single message per brand, not two cards.

**How to apply:** The card section only renders when expressions exist; the card builder
(`build_instagram_daily_insights_card`) returns `None` when only the title would be present, so an
empty extraction simply omits the section — it does not error.

## Data-gap gotcha (houseofb sheet)
The houseofb review sheet (`total_RD`) is uploaded in batches, so individual calendar dates can have
ZERO reviews (e.g. 2026-06-17 was empty while 06-18 had data). `date_offset=2` (그저께) can therefore
legitimately yield 0 expressions on some run days — this is expected, not a bug. To preview/verify
rendering, pass an explicit date that has data to `scripts/preview_houseofb_review_exprs.py`.
