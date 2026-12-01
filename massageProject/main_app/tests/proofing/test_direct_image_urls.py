"""Proof images load straight from storage (ADR 0006): pages render signed
URLs into `src`, and the same file keeps the same URL for a 6-hour block so
the browser cache works."""
from datetime import datetime, timezone as dt_timezone
from unittest import mock

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.test import SimpleTestCase
from django.urls import reverse
from google.oauth2 import service_account
from storages.backends.gcloud import GoogleCloudStorage

from massageProject.main_app.models import Image
from massageProject.main_app.tests.proofing.test_client_preview import ClientPreviewTestBase
from massageProject.main_app.tests.proofing.test_photo_proofing import ProofingModelsBase
from massageProject.main_app.views import _signed_proof_url


def _fake_gcs_storage():
    """A real GCS backend with a throwaway key: signing is done locally, so
    no network is touched."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption(),
    ).decode()
    credentials = service_account.Credentials.from_service_account_info({
        'type': 'service_account', 'project_id': 'test', 'private_key_id': 'k',
        'private_key': pem, 'client_email': 'signer@test.iam.gserviceaccount.com',
        'client_id': '1', 'token_uri': 'https://oauth2.googleapis.com/token',
    })
    # project_id given, so building the client needs no network lookup.
    return GoogleCloudStorage(bucket_name='proofs', project_id='test', credentials=credentials)


def _at(hour, minute=0):
    return datetime(2026, 12, 1, hour, minute, tzinfo=dt_timezone.utc)


class SignedProofUrlTest(SimpleTestCase):
    def setUp(self):
        self.storage = _fake_gcs_storage()
        patcher = mock.patch('massageProject.main_app.views.default_storage', self.storage)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _url_at(self, moment, path='galleries/proofing/1/a.webp'):
        with mock.patch('massageProject.main_app.views.timezone.now', return_value=moment), \
                mock.patch('google.cloud.storage._signing._NOW', return_value=moment):
            return _signed_proof_url(path)

    def test_same_file_gets_the_same_url_within_a_six_hour_block(self):
        self.assertEqual(self._url_at(_at(12, 5)), self._url_at(_at(17, 55)))

    def test_url_changes_in_the_next_block(self):
        self.assertNotEqual(self._url_at(_at(17, 55)), self._url_at(_at(18, 5)))

    def test_url_stays_valid_until_the_end_of_the_next_block(self):
        # 12:05 is in the 12:00-18:00 block; the next one ends at midnight.
        url = self._url_at(_at(12, 5))
        midnight = int(datetime(2026, 12, 2, tzinfo=dt_timezone.utc).timestamp())
        self.assertIn(f'Expires={midnight}', url)

    def test_different_files_get_different_urls(self):
        self.assertNotEqual(
            self._url_at(_at(12), 'galleries/proofing/1/a.webp'),
            self._url_at(_at(12), 'galleries/proofing/1/b.webp'),
        )


class ProofPageImageUrlsTest(ClientPreviewTestBase):
    """Every page showing proofs puts storage URLs straight into the HTML, so
    the browser never asks Django for an image."""

    def setUp(self):
        super().setUp()
        for image in (self.marked_image, self.unmarked_image):
            image.thumbnail = default_storage.save(
                f'gallery/photos/thumbs/{image.pk}.webp', ContentFile(b'thumb'),
            )
            image.save(update_fields=['thumbnail'])

    def _proofing_page(self):
        self.client.force_login(self.client_user)
        return self.client.get(reverse('photo_proofing'))

    def test_grid_shows_the_stored_thumbnail(self):
        response = self._proofing_page()
        self.assertContains(response, f'src="{default_storage.url(self.marked_image.thumbnail.name)}"')

    def test_photo_viewer_gets_the_stored_viewer_copy(self):
        response = self._proofing_page()
        self.assertContains(response, f'data-full="{default_storage.url(self.marked_image.image.name)}"')

    def test_proofing_page_links_no_per_image_django_route(self):
        response = self._proofing_page()
        self.assertNotContains(response, '/profile/photos/img/')

    def test_client_preview_shows_exactly_the_clients_images(self):
        clients = self._proofing_page().context['photos']
        self.client.force_login(self.specialist_user)
        preview = self.client.get(self.preview_url)
        self.assertEqual(preview.context['photos'], clients)
        self.assertNotContains(
            preview, reverse('client_preview_image', args=[self.reservation.pk, self.marked_image.pk]),
        )

    def test_marked_photos_grid_shows_the_stored_thumbnail(self):
        self.client.force_login(self.specialist_user)
        response = self.client.get(reverse('marked_photos', args=[self.reservation.pk]))
        self.assertContains(response, f'src="{default_storage.url(self.marked_image.thumbnail.name)}"')
        self.assertNotContains(
            response, f'src="{reverse("marked_photo_image", args=[self.reservation.pk, self.marked_image.pk])}"',
        )


class ProofPagesWithTiedOrderTest(ProofingModelsBase):
    """Photos sharing an `order` value appear exactly once across pages."""

    def test_no_duplicates_or_gaps_across_pages(self):
        # self.image (order 0) plus 79 more, every one at order 0; then touch
        # the earliest rows so their physical order in the table changes.
        ids = [self.image.pk] + [
            Image.objects.create(gallery=self.gallery, order=0, image=f'gallery/photos/t{i}.webp').pk
            for i in range(79)
        ]
        Image.objects.filter(pk__in=ids[:30]).update(alt_text='touched')
        self.client.force_login(self.user)
        shown = []
        for page in (1, 2):
            response = self.client.get(reverse('photo_proofing'), {'page': page})
            shown += [photo['id'] for photo in response.context['photos']]
        self.assertEqual(shown, sorted(ids))
