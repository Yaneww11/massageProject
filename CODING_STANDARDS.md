# Coding standards

Judgement rules for the reviewer. Anything a tool or test can check lives in CI (`.github/workflows/ci.yml`), not here.

## Proofing images never reach a client unwatermarked (ADR 0007)

A proofing Image without a `thumbnail` predates watermarking at upload: its stored `image` is the original. Every page, download, ZIP, email and API that hands out a proofing file must go through a converted copy:

- URLs: through `_proof_image_urls(image)` in `main_app/views.py`, which returns None for an unconverted Image. A test enforces this for `_signed_proof_url`; flag any other route to a proof file's URL or bytes (e.g. `image.image.url`, `default_storage.open(image.image.name)`, a new signer).
- Bytes (downloads, ZIPs, attachments): skip or 404 an Image whose `thumbnail` is empty, as `marked_photo_download` and the ZIP do.

