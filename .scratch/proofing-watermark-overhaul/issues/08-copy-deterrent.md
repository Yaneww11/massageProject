# 08: Block right-click and saving on proofing photos

**What to build:** When the global `SiteConfiguration` toggle from issue 05 is on, the
client's proofing grid, Photo Viewer and Client Preview disable the context menu, image
dragging and iOS long-press saving on photos. When it is off, nothing is blocked. The admin
help text says plainly that this discourages copying but cannot stop screenshots.

Commit 073f9ed already prevents dragging and the context menu on the proofing pane. Put that
behaviour under the toggle rather than adding a second mechanism.

**Blocked by:** 05.

**Status:** resolved

- [ ] Toggle on: right-click, drag and long-press do nothing on proofing photos
- [ ] Toggle off: the browser behaves normally
- [ ] Marking, labelling, comments and swiping in the Photo Viewer still work with it on
- [ ] `python manage.py test` is green

## Comments

- 2026-12-02: Resolved on `feature/proofing-watermark-overhaul` (c06ee7d); review follow-ups in 9466fe6..1877b97.
