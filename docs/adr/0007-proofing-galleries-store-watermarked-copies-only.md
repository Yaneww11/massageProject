# Proofing Galleries store only watermarked copies, never originals

A Proofing Gallery's Images are watermarked during the upload request (client identity plus the gallery's Watermark Settings) and only that Proof Derivative, plus a small grid thumbnail, is stored. The original never reaches the bucket. We chose this over keeping originals privately and deriving proofs from them because the photographer already keeps every original locally and edits from their own RAW files, the site never delivers finals (ADR 0005), and the hosting cannot run background generation (ADR 0006). The stored file keeps the original's base name, and `Image.source_name` records the exact upload name, so a Marked Photo leads straight back to the local original.

## Consequences

- Watermark Settings are fixed once a gallery's first Image is uploaded. Changing them, fixing a watermark bug for an existing gallery, or changing the Reservation's client means deleting and re-uploading the Images.
- Marked Photos downloads are watermarked files; they identify picks, they are not edit sources.
- There is no derivative cache, version suffix, or "preparing" state: `proof_derivatives/` and on-demand generation go away.
- A clean, full-size copy can never leak from the site, because none exists on it.
