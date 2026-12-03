# 06: Turn the prototype into the real watermark step on the upload page

**What to build:** Replace `templates/partials/gallery/_PROTOTYPE_watermark_settings.html`
with a production version of the chosen design (variant A, reviewed 2026-11-29): three preset
cards with small previews, the large "light table" preview captioned with the chosen client's
name, and the "Настрой ръчно" controls. The design stays; the code is rewritten properly.

- New partial `templates/partials/gallery/watermark_settings.html`, included unconditionally
  as the third step of `pages/proofing_gallery_upload.html`. Remove the
  `?prototype=watermark` gate and delete the prototype file.
- Real form fields bound to the gallery's Watermark Settings (issue 05), initialised from the
  studio defaults and validated server-side.
- The chunked uploader sends them on the `create` step next to the `labels-*` fields
  (`post()` in `chunked-gallery-upload.js`); the non-JS single-shot submit saves them too.
  Resuming a draft shows that draft's saved settings.
- The locked state comes from the gallery already having Images (a resumed draft), not from
  `?locked=1`.
- Strings move to `{% trans %}`, with both catalogs updated.
- CSS moves from the inline `<style>` into `staticfiles/css/pages/my_profile.css` next to the
  `pgu-` rules; the print border's hard-coded `#fff` becomes a theme variable or gets a comment
  saying why it is fixed. JS moves to `staticfiles/js/watermark-settings.js`.
- The preview reads the preset numbers from the same Python source as the server
  (issue 05), e.g. via `json_script`, instead of its own copy.
- The preview is drawn in the browser on the photographer's first selected photo (sample
  scene until one is chosen), as in the prototype. No server preview endpoint.
- The browser draws with the same DejaVu Sans the server burns in: serve the bundled font as
  a web font (`@font-face`) from one copy of the file, with `WATERMARK_FONT_PATH` pointing at
  that same file and `DejaVu-LICENSE` kept next to it. Wait for the font to load before the
  first draw.

**Blocked by:** 05. Only useful once 03 is in, but can be built in parallel with it.

**Status:** resolved

- [ ] No `?prototype` parameter and no `_PROTOTYPE_` file remains
- [ ] Choosing photos makes no request to the server until upload starts
- [ ] Preview lettering matches a file watermarked by issue 03 (same font, size and spacing)
- [ ] Choosing a preset, changing a control, or picking a different session updates the
      preview immediately
- [ ] The settings submitted on create are the ones the uploaded files are watermarked with
- [ ] A resumed draft with Images shows the settings read-only with the "delete and upload
      again" note
- [ ] Works by keyboard only, in dark theme, and at 360 px width
- [ ] New strings are in both translation catalogs and compiled per `CLAUDE.md`
- [ ] `python manage.py test` is green

## Notes

**Decided (Q37, 2026-11-29): preview in the browser.** This replaces Q23's server endpoint
with a bundled sample photo: it costs no CGI requests on SiteGround (ADR 0006), and the
photographer sees the watermark on their own photo.

**Prototype:** the throwaway variant-A prototype lives on branch `prototype/watermark-settings`
(`templates/partials/gallery/_PROTOTYPE_watermark_settings.html`, opened with
`/profile/gallery-upload/?prototype=watermark`, `&locked=1` for the locked state). Use it as
the design reference; do not merge that branch.

## Comments

- 2026-12-02: Resolved on `feature/proofing-watermark-overhaul` (f0f73e6); review follow-ups in 9466fe6..1877b97.
