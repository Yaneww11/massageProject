# 09: Remove the on-demand Proof Derivative machinery

**What to build:** Delete what ADR 0007 made dead, once nothing serves through it: the
per-request path of `_generate_proof_derivative`, `_proof_derivative_path`,
`PROOF_DERIVATIVE_VERSION`, `serve_proof_image`, `serve_client_preview_image`,
`serve_marked_photo_image` and their URLs, the `proof_derivatives/` signal handlers in
`signals.py`, and the derivative cleanup in `Reservation.purge_finalized_proofs`. The renderer
itself stays, wherever issue 03 moved it.

**Blocked by:** 02 and 04.

**Status:** resolved

- [ ] `grep -r proof_derivatives massageProject` finds nothing outside migrations and the
      issue 04 command
- [ ] Purging finalized proofs still deletes unmarked Images and their files
- [ ] Tests for removed views are removed; nothing else loses coverage
- [ ] `python manage.py test` is green

## Comments

- 2026-12-02: Resolved on `feature/proofing-watermark-overhaul` (152d813, 9646e69); review follow-ups in 9466fe6..1877b97.
