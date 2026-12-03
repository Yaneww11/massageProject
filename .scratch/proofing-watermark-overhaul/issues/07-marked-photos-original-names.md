# 07: Show original file names in Marked Photos

**What to build:** The photographer finds each picked photo on their own computer by name.
Marked Photos shows `Image.source_name` (e.g. `DSC_2007.jpg`) under each photo, and the single
download and the zip use it as the file name with the stored file's extension (the download
is the watermarked WebP, so `DSC_2007.webp`). Clashing names inside one zip get a numeric
suffix. Images uploaded before `source_name` existed fall back to the stored name.

Independent of the storage change: `source_name` is already saved on every upload.

**Blocked by:** None (can start immediately).

**Status:** resolved

- [ ] Every marked photo shows its original name, selectable as text
- [ ] Downloaded single files and zip entries carry that name
- [ ] Two picks both named `DSC_2007.jpg` both end up in the zip
- [ ] New strings are in both translation catalogs and compiled per `CLAUDE.md`
- [ ] `python manage.py test` is green

## Comments

- 2026-12-02: Resolved on `feature/proofing-watermark-overhaul` (759dc68); review follow-ups in 9466fe6..1877b97.
