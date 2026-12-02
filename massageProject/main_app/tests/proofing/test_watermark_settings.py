"""Ticket 05 of .scratch/proofing-watermark-overhaul — Watermark Settings:
studio defaults on SiteConfiguration and a per-gallery copy."""
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse

from massageProject.main_app import watermark
from massageProject.main_app.admin import SiteConfigurationAdmin
from massageProject.main_app.models import Gallery, Image, SiteConfiguration
from massageProject.main_app.tests.gallery.test_chunked_gallery_upload import ChunkedUploadTestBase


class StudioDefaultsTest(TestCase):
    def test_studio_defaults_reproduce_todays_watermark(self):
        config = SiteConfiguration.get_solo()
        self.assertEqual(config.watermark_placement, 'tiled')
        self.assertEqual(config.watermark_density, 'normal')
        self.assertEqual(config.watermark_text_size, 'medium')
        self.assertEqual(config.watermark_opacity, 43)
        self.assertEqual(config.watermark_max_size, 1600)
        self.assertEqual(config.watermark_extra_text, '')

    def test_copy_deterrent_is_on_by_default(self):
        self.assertTrue(SiteConfiguration.get_solo().block_image_saving)


class DraftGalleryCopiesStudioDefaultsTest(ChunkedUploadTestBase):
    def _set_studio_defaults(self, **values):
        config = SiteConfiguration.get_solo()
        for field, value in values.items():
            setattr(config, field, value)
        config.save()

    def test_new_draft_gallery_starts_with_the_studios_current_defaults(self):
        self._set_studio_defaults(
            watermark_placement='center', watermark_density='dense',
            watermark_text_size='large', watermark_opacity=30,
            watermark_max_size=2048, watermark_extra_text='Studio Lumen',
        )
        gallery = Gallery.objects.get(pk=self.new_draft_id())
        self.assertEqual(gallery.watermark_placement, 'center')
        self.assertEqual(gallery.watermark_density, 'dense')
        self.assertEqual(gallery.watermark_text_size, 'large')
        self.assertEqual(gallery.watermark_opacity, 30)
        self.assertEqual(gallery.watermark_max_size, 2048)
        self.assertEqual(gallery.watermark_extra_text, 'Studio Lumen')

    def test_changing_studio_defaults_leaves_an_existing_gallery_alone(self):
        gallery_id = self.new_draft_id()
        self._set_studio_defaults(watermark_opacity=15, watermark_extra_text='Later')
        gallery = Gallery.objects.get(pk=gallery_id)
        self.assertEqual(gallery.watermark_opacity, 43)
        self.assertEqual(gallery.watermark_extra_text, '')

    def test_resuming_a_draft_keeps_the_settings_it_started_with(self):
        gallery_id = self.new_draft_id()
        self._set_studio_defaults(watermark_opacity=15)
        self.assertEqual(self.new_draft_id(), gallery_id)
        self.assertEqual(Gallery.objects.get(pk=gallery_id).watermark_opacity, 43)


class GallerySettingsLockTest(TestCase):
    def setUp(self):
        self.gallery = Gallery.objects.create(gallery_type=Gallery.TYPE_PROOFING)

    def _add_image(self):
        # The lock only looks at whether an Image row exists, so skip the
        # file pipeline (WebP conversion, storage) entirely.
        Image.objects.bulk_create([Image(gallery=self.gallery, image='gallery/photos/x.webp')])

    def test_settings_can_change_while_the_gallery_has_no_images(self):
        self.gallery.watermark_opacity = 20
        self.gallery.full_clean()  # must not raise

    def test_gallery_with_images_rejects_a_settings_change(self):
        self._add_image()
        self.gallery.watermark_opacity = 20
        with self.assertRaises(ValidationError) as ctx:
            self.gallery.full_clean()
        self.assertIn('watermark_opacity', ctx.exception.message_dict)

    def test_gallery_with_images_still_validates_other_edits(self):
        self._add_image()
        self.gallery.title = 'Renamed'
        self.gallery.full_clean()  # must not raise

    def test_opacity_outside_10_to_60_is_rejected(self):
        for value in (9, 61):
            self.gallery.watermark_opacity = value
            with self.assertRaises(ValidationError):
                self.gallery.full_clean()

    def test_extra_text_over_40_characters_is_rejected(self):
        self.gallery.watermark_extra_text = 'x' * 41
        with self.assertRaises(ValidationError):
            self.gallery.full_clean()


def _look(placement, density, text_size, opacity, max_size=1600, extra_text=''):
    """Watermark Settings shaped like `watermark.settings_of()` returns them."""
    return {
        'watermark_placement': placement, 'watermark_density': density,
        'watermark_text_size': text_size, 'watermark_opacity': opacity,
        'watermark_max_size': max_size, 'watermark_extra_text': extra_text,
    }


class PresetsTest(TestCase):
    def test_standard_preset_is_todays_look(self):
        self.assertEqual(watermark.matching_preset(_look('tiled', 'normal', 'medium', 43)), 'standard')

    def test_subtle_and_strong_presets(self):
        self.assertEqual(watermark.matching_preset(_look('tiled', 'sparse', 'small', 25)), 'subtle')
        self.assertEqual(watermark.matching_preset(_look('tiled', 'dense', 'large', 55)), 'strong')

    def test_anything_else_is_custom(self):
        self.assertIsNone(watermark.matching_preset(_look('tiled', 'normal', 'medium', 44)))
        self.assertIsNone(watermark.matching_preset(_look('corner', 'normal', 'medium', 43)))

    def test_size_and_extra_text_never_make_a_look_custom(self):
        self.assertEqual(
            watermark.matching_preset(_look('tiled', 'normal', 'medium', 43, max_size=2048, extra_text='x')),
            'standard',
        )

    def test_a_site_configuration_matches_its_preset(self):
        self.assertEqual(watermark.matching_preset(watermark.settings_of(SiteConfiguration.get_solo())), 'standard')


class StudioDefaultsAdminTest(TestCase):
    def test_admin_shows_studio_defaults_in_their_own_fieldset(self):
        from django.contrib.auth import get_user_model
        admin_user = get_user_model().objects.create_superuser(
            email='admin@example.com', phone_number='0888888899', password='testpass123',
        )
        self.client.force_login(admin_user)
        config = SiteConfiguration.get_solo()
        response = self.client.get(reverse('admin:main_app_siteconfiguration_change', args=[config.pk]))
        self.assertContains(response, 'name="watermark_opacity"')
        self.assertContains(response, 'name="block_image_saving"')
        fieldsets = dict(SiteConfigurationAdmin.fieldsets)
        watermark_fieldset = next(
            opts['fields'] for opts in fieldsets.values() if 'watermark_opacity' in opts['fields']
        )
        self.assertEqual(set(watermark_fieldset), set(watermark.SETTING_FIELDS))
