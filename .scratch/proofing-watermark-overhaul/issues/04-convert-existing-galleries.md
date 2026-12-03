# 04: Convert existing proofing galleries in place

**What to build:** A one-time management command, `convert_proofing_to_watermarked`, that
brings every existing Proofing Gallery onto the ADR 0007 layout without touching client
state. For each Image: read the stored original, write the watermarked viewer copy and
thumbnail with the issue 03 renderer, using the Reservation client's identity and the
Standard preset (today's look), point `Image.image` at the new file, then delete the
original. Once every gallery is done, delete everything under `proof_derivatives/`.

Covers published galleries (`Reservation.gallery`), Draft Galleries (`draft_reservation`)
and finalized or purged galleries whose Marked Photos are still shown. Image rows,
ImageProof marks, PhotoLabels and comments are never touched.

**Blocked by:** 03.

**Status:** resolved

- [ ] `--dry-run` lists what would change and writes nothing
- [ ] An original is deleted only after both new files are saved and `Image` is updated
- [ ] Re-running skips Images already converted (idempotent) and resumes after a crash
- [ ] After a run, the live reservation's client still sees all their marks, labels and comments
- [ ] No unwatermarked file remains under `reservations/*/proofing/`
- [ ] `python manage.py test` is green (command tested against local storage)

## Notes

Deleting originals is irreversible. Before running on production, confirm the photographer
has the local originals for every gallery being converted, or copy `reservations/` to a
backup path first.

## Comments

- 2026-12-02: Resolved on `feature/proofing-watermark-overhaul` (7b3c0f0); review follow-ups in 9466fe6..1877b97.
