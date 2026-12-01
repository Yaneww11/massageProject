"""Ticket 03 of .scratch/proofing-watermark-overhaul: a Proofing Gallery stores
only watermarked copies (ADR 0007)."""
import os
from io import BytesIO

from PIL import Image as PILImage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from massageProject.main_app.models import Gallery, Image, Reservation, SiteConfiguration
from massageProject.main_app.tests.gallery.test_chunked_gallery_upload import ChunkedUploadTestBase
from massageProject.main_app.tests.helpers import make_uploaded_jpeg


def _stored_files(root):
    found = set()
    for folder, _dirs, files in os.walk(root):
        for name in files:
            found.add(os.path.relpath(os.path.join(folder, name), root))
    return found


def _is_watermarked(path, color=(255, 0, 0)):
    """make_uploaded_jpeg() fills a single colour; the watermark adds white
    and dark pixels that are far from it."""
    with PILImage.open(path) as image:
        pixels = image.convert('RGB').getdata()
        far = sum(1 for p in pixels if sum(abs(a - b) for a, b in zip(p, color)) > 90)
        return far / len(pixels) > 0.01


class WatermarkAtUploadTest(ChunkedUploadTestBase):
    def _folder(self):
        return f'reservations/{self.reservation.pk}/proofing'

    def test_a_chunk_stores_exactly_a_watermarked_viewer_copy_and_thumbnail(self):
        gallery_id = self.new_draft_id()
        response = self.send_chunk(gallery_id, [make_uploaded_jpeg('DSC_2007.JPG', size=(3000, 2000))])
        self.assertEqual(response.json()['saved'], 1)

        folder = self._folder()
        self.assertEqual(
            _stored_files(self.tmp_media),
            {f'{folder}/DSC_2007.webp', f'{folder}/thumbs/DSC_2007.webp'},
        )
        image = Image.objects.get(gallery_id=gallery_id)
        self.assertEqual(image.image.name, f'{folder}/DSC_2007.webp')
        self.assertEqual(image.thumbnail.name, f'{folder}/thumbs/DSC_2007.webp')
        self.assertEqual(image.source_name, 'DSC_2007.JPG')
        # Studio default largest client size is 1600 px.
        self.assertEqual((image.width, image.height), (1600, 1067))
        with PILImage.open(image.thumbnail.path) as thumbnail:
            self.assertEqual(thumbnail.size, (480, 320))
        self.assertTrue(_is_watermarked(image.image.path))
        self.assertTrue(_is_watermarked(image.thumbnail.path))

    def test_the_gallery_settings_apply_not_the_current_studio_defaults(self):
        gallery_id = self.new_draft_id()
        Gallery.objects.filter(pk=gallery_id).update(watermark_max_size=1200)
        studio = SiteConfiguration.get_solo()
        studio.watermark_max_size = 2048
        studio.save()

        self.send_chunk(gallery_id, [make_uploaded_jpeg('a.jpg', size=(3000, 2000))])
        image = Image.objects.get(gallery_id=gallery_id)
        self.assertEqual((image.width, image.height), (1200, 800))

    def test_a_name_clash_gets_a_suffix_and_keeps_the_true_source_name(self):
        gallery_id = self.new_draft_id()
        self.send_chunk(gallery_id, [make_uploaded_jpeg('a.jpg', size=(800, 800))])
        self.send_chunk(gallery_id, [make_uploaded_jpeg('a.jpg', size=(900, 900))])
        images = list(Image.objects.filter(gallery_id=gallery_id).order_by('order'))
        self.assertEqual(len(images), 2)
        self.assertNotEqual(images[0].image.name, images[1].image.name)
        self.assertNotEqual(images[0].thumbnail.name, images[1].thumbnail.name)
        self.assertEqual([i.source_name for i in images], ['a.jpg', 'a.jpg'])
        self.assertEqual(len(_stored_files(self.tmp_media)), 4)

    def test_a_file_pillow_cannot_decode_fails_alone(self):
        gallery_id = self.new_draft_id()
        good = make_uploaded_jpeg('good.jpg')
        # A valid header with the image data cut off: passes validation (which
        # reads only headers) and fails on the full decode.
        whole = make_uploaded_jpeg('broken.jpg', size=(1200, 1200)).read()
        broken = SimpleUploadedFile('broken.jpg', whole[:len(whole) // 3], content_type='image/jpeg')
        response = self.send_chunk(gallery_id, [broken, good])

        payload = response.json()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(payload['saved'], 1)
        self.assertEqual(len(payload['errors']), 1)
        self.assertIn('broken.jpg', payload['errors'][0])
        self.assertEqual(
            list(Image.objects.filter(gallery_id=gallery_id).values_list('source_name', flat=True)),
            ['good.jpg'],
        )
        self.assertEqual(len(_stored_files(self.tmp_media)), 2)

    def test_too_small_and_duplicate_files_are_still_caught(self):
        gallery_id = self.new_draft_id()
        first = make_uploaded_jpeg('a.jpg')
        self.send_chunk(gallery_id, [first])
        response = self.send_chunk(gallery_id, [
            make_uploaded_jpeg('a.jpg'), make_uploaded_jpeg('tiny.jpg', size=(300, 300)),
        ])
        payload = response.json()
        self.assertEqual((payload['saved'], payload['skipped'], len(payload['errors'])), (0, 1, 1))

    def test_deleting_an_image_removes_both_files(self):
        gallery_id = self.new_draft_id()
        self.send_chunk(gallery_id, [make_uploaded_jpeg('a.jpg')])
        Image.objects.get(gallery_id=gallery_id).delete()
        self.assertEqual(_stored_files(self.tmp_media), set())


class AddProofingImagesWatermarkTest(ChunkedUploadTestBase):
    def _prepare_reservation(self):
        self.gallery = Gallery.objects.create(gallery_type=Gallery.TYPE_PROOFING, watermark_max_size=1200)
        self.reservation.gallery = self.gallery
        self.reservation.need_client_review = True
        self.reservation.save()

    def test_added_images_are_watermarked_with_the_gallery_settings(self):
        self.assertEqual(self.reservation.phase, Reservation.PHASE_AWAITING_REVIEW)
        self.client.post(
            reverse('add_proofing_images', args=[self.reservation.pk]),
            {'images': [make_uploaded_jpeg('late.jpg', size=(3000, 2000))]},
        )
        folder = f'reservations/{self.reservation.pk}/proofing'
        self.assertEqual(
            _stored_files(self.tmp_media), {f'{folder}/late.webp', f'{folder}/thumbs/late.webp'},
        )
        image = self.gallery.images.get()
        self.assertEqual((image.width, image.height), (1200, 800))
        self.assertTrue(_is_watermarked(image.image.path))

    def test_the_client_is_served_the_stored_copy_not_a_second_watermark(self):
        from massageProject.main_app.views import _proof_image_token
        self.client.post(
            reverse('add_proofing_images', args=[self.reservation.pk]),
            {'images': [make_uploaded_jpeg('late.jpg')]},
        )
        image = self.gallery.images.get()
        self.client.force_login(self.client_user)
        response = self.client.get(
            reverse('photo_proofing_image', args=[_proof_image_token(image.pk, self.client_user.pk)]),
        )
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.url.endswith(image.image.name), response.url)
        self.assertFalse(os.path.exists(os.path.join(self.tmp_media, 'proof_derivatives')))


class HomepageUploadUnchangedTest(ChunkedUploadTestBase):
    def test_an_album_image_is_converted_as_before_without_a_watermark(self):
        album = Gallery.objects.create(gallery_type=Gallery.TYPE_ALBUM, title='Album')
        image = Image(gallery=album, image=make_uploaded_jpeg('big.jpg', size=(3000, 2000)))
        image.save()
        self.assertEqual(image.image.name, 'gallery/photos/big.webp')
        self.assertEqual((image.width, image.height), (2560, 1707))
        self.assertFalse(image.thumbnail)
        self.assertFalse(_is_watermarked(image.image.path))
        self.assertEqual(_stored_files(self.tmp_media), {'gallery/photos/big.webp'})
