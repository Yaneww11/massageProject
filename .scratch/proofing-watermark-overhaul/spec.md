# Proofing watermark overhaul

Grilled on 2026-11-29. Domain terms: `CONTEXT.md` (Proof Derivative, Watermark Settings).
Decisions recorded in ADR 0006 (production is CGI on SiteGround) and ADR 0007 (Proofing
Galleries store only watermarked copies).

## Problems

1. **Missing images in Client Preview / Marked Photos.** Production runs as CGI, so every
   image request is its own Python process. Each opens a GCS file, refreshes Google
   credentials, and `google-auth` 2.55 starts a background thread for the regional access
   boundary lookup. A 60-image page hits the hosting account's thread limit:
   `RuntimeError: can't start new thread` (Sentry, `marked-photos/1855`).
   Proof Derivatives are also generated synchronously on first view, and the v3/v4 version
   bumps invalidated every cached file.
2. **Slow Photo Viewer.** Every arrow click goes through Django (process boot, auth, GCS
   `exists`, new signed URL), and the signed URL changes on every request, so the browser
   cache never hits. Nothing preloads neighbours.

## Agreed design

- **Watermark at upload, store only watermarked copies** (ADR 0007). Each upload request
  resizes to the gallery's max client size, burns in the watermark (client identity + the
  gallery's Watermark Settings), and saves two files: the Photo Viewer copy and a 480px grid
  thumbnail (both watermarked). No original, no `proof_derivatives/`, no version suffix,
  no "preparing" state, no on-demand generation.
- Files keep the original base name: `reservations/<id>/proofing/DSC_2007.webp` and
  `reservations/<id>/proofing/thumbs/DSC_2007.webp`. `Image.source_name` is shown in Marked
  Photos and used as the download file name (single and zip).
- Upload chunk size stays **6** images per request.
- **Watermark Settings** per gallery, copied from studio defaults on `SiteConfiguration`
  (staff edit them in admin, plain-language `help_text`). Fields: placement (tiled diagonal /
  centred / corner), density (sparse / normal / dense, tiled only), text size (small /
  medium / large), opacity 10–60%, max client size 1200 / 1600 / 2048, optional extra text.
  Presets Subtle / Standard (today's look) / Strong; anything else shows as custom.
  The client's identity is always in the watermark.
- Settings are edited by the Reservation's specialist or staff on the upload page,
  editable until the first Image is uploaded, then read-only ("delete and re-upload to
  change"). UI: variant A of the prototype (preset cards, a large preview on the first
  selected photo, "Настрой ръчно" disclosure). The preview is drawn in the browser with the
  same DejaVu font served as a web font; no server preview endpoint (Q37).
- **Copy deterrent**: one global `SiteConfiguration` toggle "block right-click and saving"
  (default on) for the proofing grid and Photo Viewer; help text says it deters, it can't
  stop screenshots.
- **No Django hop for images**: pages render signed GCS URLs directly. Expiry is rounded to
  the end of the next 6-hour block so the same image gets the same URL (cacheable). A
  broken image reloads the page's image links once. Photo Viewer preloads ±2 neighbours.
  Applies to the client page, Client Preview and Marked Photos; Django stays only for
  download / zip.
- Grid ordering gets an `id` tiebreak.
- Homepage / album galleries are unchanged.

## Out of scope

Logo watermarks; moving off SiteGround; changing Watermark Settings after upload.

## Tickets

| # | Ticket | Blocked by |
|---|---|---|
| 01 | Stop `can't start new thread` (hotfix) | none |
| 05 | Watermark Settings: studio defaults and per-gallery copy | none |
| 07 | Show original file names in Marked Photos | none |
| 03 | Watermark at upload, store only watermarked copies | 05 |
| 06 | Real watermark step on the upload page (from the prototype) | 05 |
| 08 | Block right-click and saving | 05 |
| 04 | Convert existing galleries in place | 03 |
| 02 | Direct, cacheable signed image URLs | 03, 04 |
| 09 | Remove the on-demand Proof Derivative machinery | 02, 04 |

Numbers are ids, not order; "Blocked by" sets the order.

## Prototype

`templates/partials/gallery/_PROTOTYPE_watermark_settings.html`, shown on the upload page
with `?prototype=watermark` (`&locked=1` for the read-only state). Ticket 06 replaces it. The
original three variants are in `prototype-watermark-variants-ABC.html` next to this spec.
Neither may reach main.

The upload page redesign (numbered steps, drop zone, one label row plus "add label", sticky
action bar) is already done and uncommitted; it ships on its own, ahead of the tickets.
