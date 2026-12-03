# 05: Watermark Settings: studio defaults and per-gallery copy

**What to build:** The data behind Watermark Settings (`CONTEXT.md`), with no behaviour change
yet.

- Studio defaults on `SiteConfiguration`: placement (tiled diagonal / centred / corner),
  density (sparse / normal / dense), text size (small / medium / large), opacity (10–60 %),
  largest client size (1200 / 1600 / 2048), optional extra text (max 40 characters).
  Defaults equal today's look (Standard preset: tiled, normal, medium, 43 %, 1600 px).
- One global `SiteConfiguration` toggle "block right-click and saving" (default on), used by
  issue 08.
- The same six settings on each proofing `Gallery`, copied from the studio defaults when its
  Draft Gallery is created, and fixed once the gallery has its first Image.
- The three presets (Subtle: sparse, small, 25 %; Standard; Strong: dense, large, 55 %) live
  in one place in Python, so the renderer (03) and the upload step (06) read the same values.

Every new `SiteConfiguration` field gets a plain-language `help_text` naming where it shows
up (the proofing upload page, the client's photo review), per `CLAUDE.md`.

**Blocked by:** None (can start immediately).

**Status:** resolved

- [ ] Migration adds the fields with defaults matching today's watermark
- [ ] A new proofing Draft Gallery starts with the studio's current defaults
- [ ] Changing studio defaults never changes an existing gallery
- [ ] A gallery that already has Images rejects settings changes in validation, not only in
      the UI
- [ ] Admin shows the studio defaults in their own fieldset with help text
- [ ] New strings are in both translation catalogs and compiled per `CLAUDE.md`
- [ ] `python manage.py test` is green

## Comments

- 2026-12-02: Resolved on `feature/proofing-watermark-overhaul` (5c0a5d0); review follow-ups in 9466fe6..1877b97.
