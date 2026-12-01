"""Ticket 04 of .scratch/proofing-watermark-overhaul: convert the proofing
galleries uploaded before ADR 0007 to watermarked copies, in place.

Real (temporary) filesystem storage: the command's whole job is which files
exist afterwards, which a mocked storage cannot show."""
import io
import os
import shutil
import tempfile
from datetime import time as time_cls, timedelta
from io import BytesIO
from unittest.mock import patch

from PIL import Image as PILImage
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import timezone

from massageProject.accounts.models import CustomUser
from massageProject.main_app.models import (
    Gallery, Image, ImageProof, PhotoLabel, Reservation, Service, Specialist, WorkingHours,
)
from massageProject.main_app.proof_derivative import render_proof_derivative

COMMAND ='convert_proofing_to_watermarked'


def _jpeg_bytes(size=(2400, 1600), color='red'):
    buffer = BytesIO()
    PILImage.new('RGB', size, color=color).save(buffer, format='JPEG')
    return buffer.getvalue()


def _is_watermarked(path, color=(255, 0, 0)):
    """The legacy originals are one flat colour; the watermark adds white and
    dark pixels far from it."""
    with PILImage.open(path) as image:
        pixels = image.convert('RGB').getdata()
        far = sum(1 for p in pixels if sum(abs(a - b) for a, b in zip(p, color)) > 90)
        return far / len(pixels) > 0.01


class ConvertProofingTestBase(TestCase):
    def setUp(self):
        self.tmp_media = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp_media, ignore_errors=True)
        storage_override = override_settings(STORAGES={
            'default': {
                'BACKEND': 'django.core.files.storage.FileSystemStorage',
                'OPTIONS': {'location': self.tmp_media, 'base_url': '/media/'},
            },
            'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
        })
        storage_override.enable()
        self.addCleanup(storage_override.disable)

        self.client_user = CustomUser.objects.create_user(
            phone_number='0888400001', email='client@example.com', password='pass12345',
            first_name='Maria', last_name='Petrova',
        )
        self.service = Service.objects.create(
            name='Shoot', description='d', price=50, duration_in_minutes=60, short_description='s',
        )
        self.specialist = Specialist.objects.create(
            name='Ivan', description='d', phone_number='0888400002', email='ivan@example.com',
        )
        WorkingHours.objects.create(
            specialist=self.specialist, day_of_week=0,
            start_time=time_cls(9, 0), end_time=time_cls(17, 0),
        )
        self.gallery = Gallery.objects.create(gallery_type=Gallery.TYPE_PROOFING)
        self.reservation = self._reservation(gallery=self.gallery, hour=10)

    def _reservation(self, hour, **kwargs):
        candidate = timezone.localdate() + timedelta(days=7)
        while candidate.weekday() != 0:
            candidate += timedelta(days=1)
        kwargs.setdefault('user', self.client_user)
        return Reservation.objects.create(
            service=self.service, specialist=self.specialist,
            date=candidate, time=time_cls(hour, 0), **kwargs,
        )

    def legacy_image(self, gallery, name, folder=None, order=0, content=None):
        """An Image as it was stored before ADR 0007: the unwatermarked
        original, no thumbnail. Assigned by name, so the upload hook that
        watermarks new uploads never runs."""
        folder = folder or f'reservations/{gallery.reservation_id}/proofing'
        stored = default_storage.save(f'{folder}/{name}', ContentFile(content or _jpeg_bytes()))
        return Image.objects.create(
            gallery=gallery, image=stored, order=order, source_name=name, width=2400, height=1600,
        )

    def run_command(self, *args):
        """Failures are logged with a traceback, which would otherwise
        interleave with the test runner's output."""
        out = io.StringIO()
        with patch('massageProject.main_app.management.commands.convert_proofing_to_watermarked.logger'):
            call_command(COMMAND, *args, stdout=out, stderr=io.StringIO())
        return out.getvalue()

    def stored_files(self):
        found = set()
        for folder, _dirs, files in os.walk(self.tmp_media):
            for name in files:
                found.add(os.path.relpath(os.path.join(folder, name), self.tmp_media))
        return found

    def path(self, name):
        return os.path.join(self.tmp_media, name)


class ConvertPublishedGalleryTest(ConvertProofingTestBase):
    def test_the_original_is_replaced_by_a_watermarked_viewer_copy_and_thumbnail(self):
        image = self.legacy_image(self.gallery, 'DSC_1001.jpg')
        original = image.image.name

        self.run_command()

        image.refresh_from_db()
        folder = f'reservations/{self.reservation.pk}/proofing'
        self.assertTrue(image.image.name.startswith(f'{folder}/DSC_1001'), image.image.name)
        self.assertTrue(image.image.name.endswith('.webp'))
        self.assertTrue(image.thumbnail.name.startswith(f'{folder}/thumbs/DSC_1001'), image.thumbnail.name)
        self.assertEqual(self.stored_files(), {image.image.name, image.thumbnail.name})
        self.assertNotIn(original, self.stored_files())
        # The Standard preset's largest client size.
        self.assertEqual((image.width, image.height), (1600, 1067))
        with PILImage.open(self.path(image.image.name)) as viewer:
            self.assertEqual(viewer.size, (1600, 1067))
        self.assertTrue(_is_watermarked(self.path(image.image.name)))
        self.assertTrue(_is_watermarked(self.path(image.thumbnail.name)))

    def test_an_original_already_named_webp_is_still_replaced(self):
        image = self.legacy_image(self.gallery, 'DSC_1002.webp')
        original = image.image.name

        self.run_command()

        image.refresh_from_db()
        self.assertNotEqual(image.image.name, original)
        self.assertEqual(self.stored_files(), {image.image.name, image.thumbnail.name})
        self.assertTrue(_is_watermarked(self.path(image.image.name)))

    def test_marks_labels_comments_and_rows_are_untouched(self):
        kept = self.legacy_image(self.gallery, 'a.jpg', order=0)
        other = self.legacy_image(self.gallery, 'b.jpg', order=1)
        label = PhotoLabel.objects.create(gallery=self.gallery, name='Print')
        proof = ImageProof.objects.create(image=kept, is_marked=True, comment='Love this one')
        proof.labels.add(label)

        self.run_command()

        self.assertEqual(
            list(self.gallery.images.values_list('pk', 'order', 'source_name')),
            [(kept.pk, 0, 'a.jpg'), (other.pk, 1, 'b.jpg')],
        )
        proof.refresh_from_db()
        self.assertTrue(proof.is_marked)
        self.assertEqual(proof.comment, 'Love this one')
        self.assertEqual(list(proof.labels.all()), [label])

    def test_an_original_outside_the_reservation_folder_moves_into_it(self):
        image = self.legacy_image(self.gallery, 'old.jpg', folder='gallery/photos')

        self.run_command()

        image.refresh_from_db()
        self.assertTrue(
            image.image.name.startswith(f'reservations/{self.reservation.pk}/proofing/'), image.image.name,
        )
        self.assertEqual(self.stored_files(), {image.image.name, image.thumbnail.name})

    def test_album_images_are_left_alone(self):
        album = Gallery.objects.create(gallery_type=Gallery.TYPE_ALBUM, title='Album')
        image = self.legacy_image(album, 'album.jpg', folder='gallery/photos')
        name = image.image.name

        self.run_command()

        image.refresh_from_db()
        self.assertEqual(image.image.name, name)
        self.assertFalse(image.thumbnail)
        self.assertEqual(self.stored_files(), {name})


class ConvertOtherGalleryStatesTest(ConvertProofingTestBase):
    def test_a_draft_gallery_uses_its_draft_reservation_client(self):
        other_client = CustomUser.objects.create_user(
            phone_number='0888400009', email='other@example.com', password='pass12345',
        )
        draft_reservation = self._reservation(hour=13, user=other_client)
        draft = Gallery.objects.create(gallery_type=Gallery.TYPE_PROOFING, draft_reservation=draft_reservation)
        image = self.legacy_image(draft, 'draft.jpg')

        with patch(
            'massageProject.main_app.management.commands.convert_proofing_to_watermarked.render_proof_derivative',
            wraps=render_proof_derivative,
        ) as render:
            self.run_command()

        image.refresh_from_db()
        self.assertTrue(image.thumbnail)
        self.assertTrue(
            image.image.name.startswith(f'reservations/{draft_reservation.pk}/proofing/'), image.image.name,
        )
        identity = render.call_args.args[1]
        self.assertIn(f'#{draft_reservation.pk}', identity)

    def test_a_finalized_and_purged_gallery_converts_its_marked_photos(self):
        image = self.legacy_image(self.gallery, 'kept.jpg')
        ImageProof.objects.create(image=image, is_marked=True)
        Reservation.all_objects.filter(pk=self.reservation.pk).update(
            proofing_finalized_at=timezone.now(), proofs_purged_at=timezone.now(),
        )

        self.run_command()

        image.refresh_from_db()
        self.assertTrue(image.thumbnail)
        self.assertTrue(_is_watermarked(self.path(image.image.name)))

    def test_a_cancelled_reservations_gallery_is_converted_too(self):
        image = self.legacy_image(self.gallery, 'x.jpg')
        Reservation.all_objects.filter(pk=self.reservation.pk).update(status=Reservation.STATUS_DELETED)

        self.run_command()

        image.refresh_from_db()
        self.assertTrue(image.thumbnail)


class DryRunTest(ConvertProofingTestBase):
    def test_dry_run_lists_the_images_and_writes_nothing(self):
        image = self.legacy_image(self.gallery, 'DSC_1.jpg')
        default_storage.save('proof_derivatives/1/abc-v4.webp', ContentFile(b'x'))
        before = self.stored_files()

        output = self.run_command('--dry-run')

        self.assertIn(image.image.name, output)
        self.assertEqual(self.stored_files(), before)
        image.refresh_from_db()
        self.assertFalse(image.thumbnail)
        self.assertTrue(image.image.name.endswith('DSC_1.jpg'))


class IdempotenceTest(ConvertProofingTestBase):
    def test_a_second_run_changes_nothing(self):
        image = self.legacy_image(self.gallery, 'DSC_1.jpg')
        self.run_command()
        image.refresh_from_db()
        names = (image.image.name, image.thumbnail.name)
        files = self.stored_files()

        with patch(
            'massageProject.main_app.management.commands.convert_proofing_to_watermarked.render_proof_derivative',
        ) as render:
            self.run_command()

        render.assert_not_called()
        image.refresh_from_db()
        self.assertEqual((image.image.name, image.thumbnail.name), names)
        self.assertEqual(self.stored_files(), files)

    def test_images_watermarked_at_upload_are_skipped(self):
        legacy = self.legacy_image(self.gallery, 'old.jpg', order=0)
        self.run_command()
        legacy.refresh_from_db()
        new = Image.objects.create(
            gallery=self.gallery, image=legacy.image.name.replace('old', 'new'),
            thumbnail='reservations/x/proofing/thumbs/new.webp', order=1,
        )
        with patch(
            'massageProject.main_app.management.commands.convert_proofing_to_watermarked.render_proof_derivative',
        ) as render:
            self.run_command()
        render.assert_not_called()
        new.refresh_from_db()
        self.assertEqual(new.thumbnail.name, 'reservations/x/proofing/thumbs/new.webp')


class CrashSafetyTest(ConvertProofingTestBase):
    def test_the_original_is_deleted_only_after_both_files_are_saved_and_the_row_updated(self):
        image = self.legacy_image(self.gallery, 'DSC_1.jpg')
        original = image.image.name
        real_delete = default_storage.delete
        seen = []

        def checking_delete(name):
            if name == original:
                row = Image.objects.get(pk=image.pk)
                seen.append((
                    row.image.name != original,
                    bool(row.thumbnail),
                    default_storage.exists(row.image.name),
                    default_storage.exists(row.thumbnail.name),
                ))
            return real_delete(name)

        with patch.object(default_storage, 'delete', side_effect=checking_delete):
            self.run_command()

        self.assertEqual(seen, [(True, True, True, True)])

    def test_a_failed_row_update_keeps_the_original_and_removes_the_new_files(self):
        image = self.legacy_image(self.gallery, 'DSC_1.jpg')
        original = image.image.name

        with patch(
            'massageProject.main_app.management.commands.convert_proofing_to_watermarked.Command._point_image_at',
            side_effect=RuntimeError('database went away'),
        ):
            self.run_command()

        image.refresh_from_db()
        self.assertEqual(image.image.name, original)
        self.assertFalse(image.thumbnail)
        self.assertEqual(self.stored_files(), {original})

    def test_a_rerun_after_a_crash_removes_the_leftover_original(self):
        # A crash between updating the row and deleting the original leaves
        # the unwatermarked file behind with nothing pointing at it.
        image = self.legacy_image(self.gallery, 'DSC_1.jpg')
        self.run_command()
        image.refresh_from_db()
        leftover = default_storage.save(
            f'reservations/{self.reservation.pk}/proofing/DSC_1.jpg', ContentFile(_jpeg_bytes()),
        )

        self.run_command()

        self.assertNotIn(leftover, self.stored_files())
        self.assertEqual(self.stored_files(), {image.image.name, image.thumbnail.name})

    def test_dry_run_reports_a_leftover_without_deleting_it(self):
        leftover = default_storage.save(
            f'reservations/{self.reservation.pk}/proofing/stray.jpg', ContentFile(_jpeg_bytes()),
        )
        output = self.run_command('--dry-run')
        self.assertIn(leftover, output)
        self.assertIn(leftover, self.stored_files())


class FailureTest(ConvertProofingTestBase):
    def test_an_unreadable_original_fails_alone_and_keeps_proof_derivatives(self):
        broken = self.legacy_image(self.gallery, 'broken.jpg', order=0, content=b'not an image')
        good = self.legacy_image(self.gallery, 'good.jpg', order=1)
        derivative = default_storage.save('proof_derivatives/1/abc-v4.webp', ContentFile(b'x'))

        output = self.run_command()

        broken.refresh_from_db()
        good.refresh_from_db()
        self.assertFalse(broken.thumbnail)
        self.assertIn(broken.image.name, self.stored_files())
        self.assertTrue(good.thumbnail)
        self.assertIn(derivative, self.stored_files())
        self.assertIn('1 failed', output)


class ProofDerivativeCleanupTest(ConvertProofingTestBase):
    def test_proof_derivatives_are_deleted_once_every_gallery_is_done(self):
        image = self.legacy_image(self.gallery, 'DSC_1.jpg')
        default_storage.save(f'proof_derivatives/{image.pk}/abc-v4.webp', ContentFile(b'x'))
        default_storage.save(f'proof_derivatives/{image.pk}/abc-v3.webp', ContentFile(b'x'))
        default_storage.save('proof_derivatives/999/def-v4.webp', ContentFile(b'x'))

        self.run_command()

        self.assertEqual([f for f in self.stored_files() if f.startswith('proof_derivatives/')], [])
        image.refresh_from_db()
        self.assertEqual(self.stored_files(), {image.image.name, image.thumbnail.name})
