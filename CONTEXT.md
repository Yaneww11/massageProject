# massageProject

A booking site for a single-provider service business (massage/photography-style studios): clients book a Reservation with a Specialist, and afterwards may review photos from a Gallery tied to that Reservation.

## Language

**Photo Proofing**:
The client-facing review step after a Reservation whose Proofing Gallery is ready: the client marks favorite Images, attaches PhotoLabels, and leaves comments, then finalizes the review.
_Avoid_: photo review, gallery review (when specifically referring to this workflow)

**ImageProof**:
One client's proofing state for a single Image — whether it's marked as a favorite, its attached PhotoLabels, and any comment left on it.
_Avoid_: proof, selection

**PhotoLabel**:
A named category (e.g. "prints") a client can attach to Images during Photo Proofing, and which the specialist reads afterwards in Marked Photos. Any number of Images may carry a given label — labels sort the client's marks into groups, they do not ration them.
_Avoid_: tag, category

**Finalizing**:
The one-way action that closes Photo Proofing for a Reservation. Once finalized, the client can no longer change any ImageProof state; only an admin can unlock it to allow further changes.
_Avoid_: submitting, locking

**Offline Selection**:
The specialist or staff recording that the client chose their photos outside the site (the Proofing Gallery was not used for the choice). It closes Photo Proofing the way Finalizing does, so the Reservation moves to editing, but no Image is marked: any marks the client left are discarded and the Proofing Gallery's Proof Derivatives are deleted, since the originals are on the specialist's computer and the choice was made elsewhere. Sends no email.
_Avoid_: manual finalizing, skipping review

**Proof Derivative**:
The watermarked copy of an Image that a Proofing Gallery keeps instead of the original. It is made when the Image is uploaded, carries the client's identity and the gallery's Watermark Settings, and is the only copy the site ever stores. The original stays on the photographer's computer and is found again by its original file name.
_Avoid_: preview, thumbnail, derivative cache

**Watermark Settings**:
How a Proofing Gallery's Proof Derivatives are watermarked and sized: watermark density, size, opacity, placement, and the largest size a client can see. Each new gallery starts from the studio's defaults and may override them; they are fixed once the gallery's first Image is uploaded, and changing them means uploading the Images again. The client's identity is always part of the watermark.
_Avoid_: protection settings, proof settings

**Photo Viewer**:
The full-screen, one-Image-at-a-time view inside Photo Proofing, opened by clicking an Image in the grid. The client steps through the Proofing Gallery in it and can mark, label, comment on, or pick an Image for comparison without returning to the grid.
_Avoid_: lightbox, modal, zoom

**Proofing Gallery**:
The Gallery attached to a Reservation (`Reservation.gallery`) that the client reviews during Photo Proofing. A Gallery only becomes a Proofing Gallery once it has been Published; before that it is a Draft Gallery. While the Reservation awaits client review, the specialist or staff may add more Images to it; this sends no email and leaves existing ImageProof state untouched.
_Avoid_: the gallery, reservation gallery

**Draft Gallery**:
A Gallery whose images are still being uploaded — not yet attached to its Reservation, and never seen by the client. Uploading hundreds of images takes many requests, so a Gallery exists in this state for minutes at a time, and can be abandoned and resumed. Becomes a Proofing Gallery on Publishing.
_Avoid_: unfinished gallery, pending gallery, incomplete upload

**Publishing**:
The step that ends a Draft Gallery: it attaches the Gallery to its Reservation and notifies the client. Separate from uploading, and the only thing that emails the client — so a half-uploaded gallery never announces itself.
_Avoid_: finishing upload, completing the gallery

**Client Preview**:
A read-only rendering of Photo Proofing for one Reservation awaiting client review, exactly as its client sees it right now — their marks, PhotoLabels, comments, and Proof Derivatives watermarked with the client's identity — opened by the Reservation's specialist or by staff to check the Proofing Gallery. It can never change ImageProof state or perform Finalizing.
_Avoid_: impersonation, login as client

**Marked Photos**:
The specialist-facing view of the Images a client marked as favorite during Photo Proofing (with their PhotoLabels and comments), shown once Finalizing has happened. Each shows its original file name, so the specialist can find and edit the matching original on their own computer.
_Avoid_: selections, picks, client selections

**Final Delivery**:
The one-way action of recording that the specialist has handed the final photos to the client outside the site. Timestamped by `finals_delivered_at`.
_Avoid_: sending finals

**Time Off**:
A one-off period (a start and end moment, spanning hours or whole days) during which a Specialist is unavailable even though it falls inside their regular WorkingHours. No new Reservation can be booked or rescheduled into it, by anyone; it cannot be created over an existing active Reservation. Clients see its slots simply as unavailable, never the reason. Recurring unavailability is a WorkingHours change, not Time Off.
_Avoid_: offline, holiday, block, absence (in code)

**Upcoming Reservation**:
A Reservation whose date and time are at or after the current moment, whatever its status. A time-based split, used to order the staff/specialist reservations table.
_Avoid_: active reservation (that is the `active` status, not a point in time)

**Past Reservation**:
A Reservation whose date and time are before the current moment, whatever its status — including an `active` one nobody has closed yet. Not the same as the statuses `completed` / `no_show`.
_Avoid_: completed reservation, history
