# 03: Watermark at upload and store only watermarked copies

**What to build:** A Proofing Gallery never stores an original (ADR 0007). Every image that
reaches the server through the proofing upload page or `add_proofing_images` is turned into
two watermarked files in the same request, and the uploaded file is discarded.

- Resize to the gallery's largest client size, burn in the watermark (the Reservation
  client's identity `"{name|phone|email} · #{reservation.pk}"` plus the gallery's extra text,
  drawn with the gallery's Watermark Settings), save as WebP.
- Save a 480 px thumbnail with the same watermark scaled down.
- Paths keep the original base name: `reservations/<id>/proofing/<name>.webp` and
  `reservations/<id>/proofing/thumbs/<name>.webp`. Storage adds a suffix on a clash;
  `source_name` keeps the true name.
- Reuse the Pillow code in `_generate_proof_derivative` (bundled DejaVu font, brick tiling,
  −30° rotation) as the renderer, extended for placement, density, size and opacity.
  Proofing images skip the generic 2560 px `WebPImageFieldsMixin` conversion; other gallery
  types keep it unchanged.
- Chunk size stays 6 per request.

The client is known at upload time: a Draft Gallery has `draft_reservation`, and
`add_proofing_images` has its Reservation.

**Blocked by:** 05.

**Status:** resolved

- [ ] After a proofing upload, the bucket holds exactly two files per Image, both
      watermarked; nothing unwatermarked is written under `reservations/`
- [ ] The watermark uses the gallery's settings, not the studio's current defaults
- [ ] Homepage and album galleries upload exactly as before
- [ ] `MIN_DIMENSION` and the duplicate-file check (`source_name`, `source_size`) still work
- [ ] A Pillow error on one file fails that file with a message, not the whole chunk
- [ ] `python manage.py test` is green

## Notes

**Not verified locally:** request time on SiteGround CGI. Time one 6-image chunk of real
24 MP photos after deploy; if it nears the host limit, lower `GALLERY_UPLOAD_CHUNK_SIZE`
(a setting, no code change).

## Comments

- 2026-12-02: Resolved on `feature/proofing-watermark-overhaul` (f582ccc); review follow-ups in 9466fe6..1877b97.
