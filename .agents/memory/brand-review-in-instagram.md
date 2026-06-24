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

## Combined-mode resilience: "either source succeeds → still alert"
In combined mode the review and Instagram halves can each fail independently, and the alert must still
go out if EITHER produced content. Three failure paths are individually covered: IG has 0 posts, IG
insight extraction raises (e.g. Gemini error), and IG fetch raises (e.g. token invalidation). The
single fallback primitive is `send_review_only_card()` in `run_instagram_daily.py` — reuse it; do not
invent divergent fallbacks. `send_instagram_daily_insights` already handles IG-only (review fails, IG ok).

**Why:** Gemini 503s and Instagram token invalidation have each caused a whole day's review to be
silently dropped.

**How to apply:** Guard the caller-side fallback with `not ig_sent` so success paths never double-send,
and isolate post-send side effects (e.g. benchmark file writes) in try/except so they can't be misread
as an IG failure that re-triggers the fallback.

## Data-gap gotcha (houseofb sheet)
The houseofb review sheet (`total_RD`) is uploaded in batches, so individual calendar dates can have
ZERO reviews (e.g. 2026-06-17 was empty while 06-18 had data). `date_offset=2` (그저께) can therefore
legitimately yield 0 expressions on some run days — this is expected, not a bug. To preview/verify
rendering, pass an explicit date that has data to `scripts/preview_houseofb_review_exprs.py`.
