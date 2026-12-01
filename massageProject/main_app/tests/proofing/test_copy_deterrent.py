from django.test import Client
from django.urls import reverse

from massageProject.main_app.models import SiteConfiguration
from massageProject.main_app.tests.proofing.test_client_preview import ClientPreviewTestBase
from massageProject.main_app.tests.proofing.test_photo_proofing import ProofingModelsBase


def _set_block_image_saving(value):
    config = SiteConfiguration.get_solo()
    config.block_image_saving = value
    config.save()


class CopyDeterrentAssertions:
    """The page blocks the context menu, image dragging and iOS long-press
    saving only when SiteConfiguration.block_image_saving is on."""

    def assert_blocked(self, response):
        self.assertContains(response, '<section class="proof-page is-save-blocked">')
        self.assertContains(response, 'const blockSaving = true;')
        self.assertContains(response, 'class="proof-tile-img" draggable="false"')

    def assert_not_blocked(self, response):
        self.assertContains(response, '<section class="proof-page">')
        self.assertContains(response, 'const blockSaving = false;')
        self.assertNotContains(response, 'draggable="false"')


class ClientProofingCopyDeterrentTest(CopyDeterrentAssertions, ProofingModelsBase):
    def setUp(self):
        super().setUp()
        self.client = Client()
        self.client.force_login(self.user)

    def test_blocked_by_default(self):
        self.assert_blocked(self.client.get(reverse('photo_proofing')))

    def test_toggle_off_leaves_the_browser_alone(self):
        _set_block_image_saving(False)
        self.assert_not_blocked(self.client.get(reverse('photo_proofing')))


class ClientPreviewCopyDeterrentTest(CopyDeterrentAssertions, ClientPreviewTestBase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.specialist_user)

    def test_blocked_when_toggle_on(self):
        _set_block_image_saving(True)
        self.assert_blocked(self.client.get(self.preview_url))

    def test_toggle_off_leaves_the_browser_alone(self):
        _set_block_image_saving(False)
        self.assert_not_blocked(self.client.get(self.preview_url))
