# 01: Stop `can't start new thread` on image requests

**What to build:** Images on Marked Photos, Client Preview and the client's proofing page stop
failing to load. Production is CGI (ADR 0006): every image request is its own Python process,
and `google-auth` 2.55 starts a background thread for the regional access boundary lookup on
every credential refresh. With a 60-image grid the hosting account hits its thread limit and
the request dies with `RuntimeError: can't start new thread` (Sentry, `marked-photos/1855`).

In `massageProject/settings.py`, right after `GS_CREDENTIALS` is built, call
`GS_CREDENTIALS._set_blocking_regional_access_boundary_lookup()` so the lookup runs in the
request thread. The method is private (present in 2.55.2, `google/auth/credentials.py`), so pin
`google-auth==2.55.2` in `requirements.txt` with a comment pointing at ADR 0006.

This is a stop-gap that ships alone, ahead of everything else. Issue 02 removes the
one-request-per-image pattern for good.

**Blocked by:** None (can start immediately).

**Status:** resolved

- [ ] Settings call the blocking-lookup switch only when `USE_GCS_STORAGE` is on
- [ ] `google-auth` is pinned with a comment explaining why
- [ ] `python manage.py test` is green

## Notes

**Not verifiable locally:** the thread limit only exists on SiteGround. After deploy, open a
60-image Marked Photos page and check Sentry for no new `can't start new thread` events.

## Comments

- 2026-12-02: Resolved on `feature/proofing-watermark-overhaul` (9090155); review follow-ups in 9466fe6..1877b97.
