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
from massageProject.main_app.views import _proof_image_urls, _signed_proof_url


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


class ProofImageUrlsTest(SimpleTestCase):
    """_proof_image_urls is the gate between a proofing Image and a signed URL."""

    def test_an_unconverted_image_gets_no_urls(self):
        image = Image(image='reservations/1/proofing/original.webp', thumbnail='')
        self.assertEqual(_proof_image_urls(image), {'thumbnail': None, 'viewer': None})

    def test_a_converted_image_gets_both_urls(self):
        from unittest import mock
        image = Image(
            image='reservations/1/proofing/a.webp', thumbnail='reservations/1/proofing/thumbs/a.webp',
        )
        with mock.patch('massageProject.main_app.views.default_storage', _fake_gcs_storage()):
            urls = _proof_image_urls(image)
        self.assertIn('thumbs/a.webp', urls['thumbnail'])
        self.assertIn('proofing/a.webp', urls['viewer'])


class ProofSigningHasOneGateTest(SimpleTestCase):
    """Guardrail for ADR 0007: only _proof_image_urls may call _signed_proof_url,
    so no page can sign a proofing Image's unwatermarked original."""

    def test_signed_proof_url_is_only_called_from_proof_image_urls(self):
        import ast
        from pathlib import Path

        app_dir = Path(__file__).resolve().parents[2]
        offenders = []
        for path in app_dir.rglob('*.py'):
            if 'tests' in path.relative_to(app_dir).parts:
                continue
            tree = ast.parse(path.read_text(), filename=str(path))
            for func in ast.walk(tree):
                if not isinstance(func, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                if func.name == '_proof_image_urls':
                    continue
                for node in ast.walk(func):
                    if isinstance(node, ast.Name) and node.id == '_signed_proof_url' and func.name != '_signed_proof_url':
                        offenders.append(f'{path.relative_to(app_dir)}:{node.lineno} in {func.name}()')
        self.assertEqual(
            offenders, [],
            'Sign proof files through _proof_image_urls(image), which refuses unconverted originals:\n'
            + '\n'.join(offenders),
        )
