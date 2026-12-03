# 02: Load proof images straight from storage with cacheable URLs

**What to build:** Proofing pages stop calling Django once per image (ADR 0006). The client's
proofing page, Client Preview and Marked Photos render signed GCS URLs directly into `src`:
the thumbnail in the grid and the viewer copy in the Photo Viewer.

- Signed URL expiry is rounded up to the end of the next 6-hour block, so the same file gets
  the same URL within a block and the browser cache works.
- If an image fails to load (an expired link on a long-open page), the page reloads once to
  get fresh links, never in a loop.
- The Photo Viewer preloads the two images on each side of the current one.
- Grid ordering becomes `['order', 'id']`, so tied `order` values don't duplicate or skip
  photos between pages.
- Django keeps only the single download and zip endpoints for Marked Photos.

Agreed trade-off: the signed URL is the only access check for an image, as today's redirect
target already is. The referer check in `serve_proof_image` goes away.

**Blocked by:** 03 and 04. Rendering direct URLs before every Image has its stored
watermarked files would point existing galleries at files that don't exist.

**Status:** resolved

- [ ] Opening a 60-image page makes no per-image Django requests
- [ ] Stepping back and forth in the Photo Viewer re-downloads nothing already seen
- [ ] No duplicates or gaps across pages when `order` ties
- [ ] Client Preview still shows exactly what the client sees
- [ ] `python manage.py test` is green

## Comments

- 2026-12-02: Resolved on `feature/proofing-watermark-overhaul` (f9e5763); review follow-ups in 9466fe6..1877b97.
