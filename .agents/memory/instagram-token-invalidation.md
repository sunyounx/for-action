---
name: Instagram token invalidation (error 190 / subcode 460)
description: When IG/FB access token shows "session has been invalidated", auto-refresh cannot recover it; needs human re-issue.
---

# Instagram/Facebook access token invalidation

## Symptom
Pipeline logs for ALL instagram targets show:
`Instagram API 오류: Error validating access token: The session has been
invalidated because the user changed their password or Facebook has changed
the session for security reasons.`
→ "당일 게시물 없음. 종료." (0 posts collected for every account)

Token auto-refresh job (00:50 KST, token_refresh.py via APP_ID/APP_SECRET) also
fails with the SAME message: "장기 토큰 교환 실패: ... session has been invalidated".

## Why it cannot self-heal
This is Graph API error 190 / subcode 460 — the token was invalidated by a
**password change on the IG/FB account** or a Facebook security action. An
invalidated token CANNOT be exchanged/extended with app credentials. The
long-lived-token exchange only works on a still-valid token.

**Why it matters for houseofb specifically:** houseofb sends a COMBINED card
(review expressions merged into the instagram card) and skips the separate
review report. If instagram collection returns 0 posts, houseofb effectively
sends nothing meaningful even though review extraction succeeded.

## How to apply (fix)
1. Re-issue a fresh Instagram access token from Meta tooling (Graph API Explorer
   / business integration); if the account password was changed, that is the
   root cause — re-login then regenerate.
2. Replace the Replit Secret `INSTAGRAM_ACCESS_TOKEN` with the new value.
3. Redeploy / restart, then `POST /run` to re-send. Auto-refresh resumes working
   once the stored token is valid again.

## Non-issue to not chase
Around the same runs, Google Sheets OAuth logs `userinfo 조회 HTTP 401 Invalid
Credentials`, but reviews still read & cache fine — the userinfo probe is
non-fatal; sheet reading is unaffected. Do not conflate it with the IG failure.
