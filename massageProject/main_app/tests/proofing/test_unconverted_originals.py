"""A proofing Image without a thumbnail was uploaded before watermarking moved
to upload time (ADR 0007), so its stored file is the unwatermarked original.
No page may link to it and no endpoint may hand it out."""
import zipfile
from io import BytesIO

from django.core.files.storage import default_storage
from django.test import SimpleTestCase
from django.urls import reverse

from massageProject.main_app.models import Image
from massageProject.main_app.tests.proofing.test_client_preview import ClientPreviewTestBase
from massageProject.main_app.tests.proofing.test_direct_image_urls import _fake_gcs_storage
from massageProject.main_app.views import _signed_proof_url


class UnconvertedOriginalsTest(ClientPreviewTestBase):
    def setUp(self):
        super().setUp()
        Image.objects.filter(pk__in=[self.marked_image.pk, self.unmarked_image.pk]).update(thumbnail='')
        self.original_urls = [
            default_storage.url(self.marked_image.image.name),
            default_storage.url(self.unmarked_image.image.name),
        ]

    def assertLinksNoOriginal(self, response):
        self.assertEqual(response.status_code, 200)
        for url in self.original_urls:
            self.assertNotContains(response, url)
        self.assertNotContains(response, 'src="None"')
        self.assertNotContains(response, 'data-full="None"')

    def test_client_page_links_no_original(self):
        self.client.force_login(self.client_user)
        self.assertLinksNoOriginal(self.client.get(reverse('photo_proofing')))

    def test_client_preview_links_no_original(self):
        self.client.force_login(self.specialist_user)
        self.assertLinksNoOriginal(self.client.get(self.preview_url))

    def test_client_page_cannot_add_an_unconverted_image_to_compare(self):
        # It has no viewer copy, so a Compare pane would show nothing.
        self.client.force_login(self.client_user)
        response = self.client.get(reverse('photo_proofing'))
        self.assertContains(
            response, 'class="proof-compare-btn" aria-pressed="false" aria-label="Добави за сравнение" disabled>',
            count=2,
        )

    def test_marked_photos_keeps_the_tile_but_links_no_original(self):
        self.client.force_login(self.specialist_user)
        response = self.client.get(reverse('marked_photos', args=[self.reservation.pk]))
        self.assertLinksNoOriginal(response)
        self.assertEqual(list(response.context['marked_images']), [self.marked_image])

    def test_marked_photos_offers_no_download_for_an_original(self):
        self.client.force_login(self.specialist_user)
        response = self.client.get(reverse('marked_photos', args=[self.reservation.pk]))
        self.assertNotContains(
            response, reverse('marked_photo_download', args=[self.reservation.pk, self.marked_image.pk]),
        )

    def test_single_download_refuses_an_original(self):
        self.client.force_login(self.specialist_user)
        response = self.client.get(
            reverse('marked_photo_download', args=[self.reservation.pk, self.marked_image.pk]),
        )
        self.assertEqual(response.status_code, 404)

    def test_zip_leaves_originals_out(self):
        self.client.force_login(self.specialist_user)
        response = self.client.get(reverse('marked_photos_zip', args=[self.reservation.pk]))
        self.assertEqual(zipfile.ZipFile(BytesIO(response.content)).namelist(), [])


class SignedProofUrlOfNothingTest(SimpleTestCase):
    """Signing an empty name would sign the bucket root, and a signed GET on
    the bucket lists its objects."""

    def test_empty_or_missing_path_signs_nothing(self):
        from unittest import mock
        with mock.patch('massageProject.main_app.views.default_storage', _fake_gcs_storage()):
            self.assertIsNone(_signed_proof_url(''))
            self.assertIsNone(_signed_proof_url(None))
