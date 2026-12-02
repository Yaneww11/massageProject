"""Ticket 06 of .scratch/proofing-watermark-overhaul — the Watermark Settings
step on the proofing upload page."""
import os

from django.contrib.staticfiles import finders
from django.test import TestCase

from massageProject.main_app.models import Gallery, SiteConfiguration
from massageProject.main_app.proof_derivative import WATERMARK_FONT_PATH
from massageProject.main_app.tests.gallery.test_chunked_gallery_upload import ChunkedUploadTestBase
from massageProject.main_app.tests.helpers import make_uploaded_jpeg

CUSTOM = {
    'watermark_placement': 'center', 'watermark_density': 'dense',
    'watermark_text_size': 'large', 'watermark_opacity': '30',
    'watermark_max_size': '2048', 'watermark_extra_text': 'Studio Lumen',
}


class CreateStepSavesSettingsTest(ChunkedUploadTestBase):
    def create_with(self, settings, reservation=None):
        data = {
            'step': 'create', 'reservation': (reservation or self.reservation).pk,
            'labels-TOTAL_FORMS': '0', 'labels-INITIAL_FORMS': '0',
            'labels-MIN_NUM_FORMS': '0', 'labels-MAX_NUM_FORMS': '1000',
        }
        data.update(settings)
        return self.client.post(self.url, data)

    def test_new_draft_gets_the_submitted_settings(self):
        gallery = Gallery.objects.get(pk=self.create_with(CUSTOM).json()['gallery_id'])
        self.assertEqual(gallery.watermark_placement, 'center')
        self.assertEqual(gallery.watermark_density, 'dense')
        self.assertEqual(gallery.watermark_text_size, 'large')
        self.assertEqual(gallery.watermark_opacity, 30)
        self.assertEqual(gallery.watermark_max_size, 2048)
        self.assertEqual(gallery.watermark_extra_text, 'Studio Lumen')

    def test_out_of_range_settings_are_refused_and_create_no_draft(self):
        for bad in ({'watermark_opacity': '61'}, {'watermark_placement': 'everywhere'},
                    {'watermark_extra_text': 'x' * 41}, {'watermark_max_size': '4000'}):
            response = self.create_with(dict(CUSTOM, **bad))
            self.assertEqual(response.status_code, 400, bad)
            self.assertFalse(Gallery.objects.filter(gallery_type=Gallery.TYPE_PROOFING).exists())

    def test_resuming_an_empty_draft_takes_the_newly_submitted_settings(self):
        gallery_id = self.create_with(CUSTOM).json()['gallery_id']
        self.assertEqual(
            self.create_with(dict(CUSTOM, watermark_opacity='20')).json()['gallery_id'], gallery_id,
        )
        self.assertEqual(Gallery.objects.get(pk=gallery_id).watermark_opacity, 20)

    def test_resuming_a_draft_with_images_keeps_its_settings(self):
        gallery_id = self.create_with(CUSTOM).json()['gallery_id']
        self.send_chunk(gallery_id, [make_uploaded_jpeg('a.jpg')])
        response = self.create_with(dict(CUSTOM, watermark_opacity='20', watermark_placement='tiled'))
        self.assertEqual(response.status_code, 200)
        gallery = Gallery.objects.get(pk=gallery_id)
        self.assertEqual(gallery.watermark_opacity, 30)
        self.assertEqual(gallery.watermark_placement, 'center')


class SingleShotSavesSettingsTest(ChunkedUploadTestBase):
    def submit(self, settings):
        data = {
            'reservation': self.reservation.pk, 'images': [make_uploaded_jpeg('a.jpg')],
            'labels-TOTAL_FORMS': '0', 'labels-INITIAL_FORMS': '0',
            'labels-MIN_NUM_FORMS': '0', 'labels-MAX_NUM_FORMS': '1000',
        }
        data.update(settings)
        return self.client.post(self.url, data)

    def test_plain_submit_watermarks_the_gallery_with_the_submitted_settings(self):
        self.assertEqual(self.submit(CUSTOM).status_code, 302)
        gallery = Gallery.objects.get(gallery_type=Gallery.TYPE_PROOFING)
        self.assertEqual(gallery.watermark_placement, 'center')
        self.assertEqual(gallery.watermark_opacity, 30)
        self.assertEqual(gallery.watermark_extra_text, 'Studio Lumen')

    def test_plain_submit_with_bad_settings_shows_the_page_again(self):
        response = self.submit(dict(CUSTOM, watermark_opacity='99'))
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Gallery.objects.filter(gallery_type=Gallery.TYPE_PROOFING).exists())
        self.assertContains(response, 'name="watermark_opacity"')


class UploadPageShowsSettingsTest(ChunkedUploadTestBase):
    def page_data(self, response):
        return response.context['watermark_data']

    def test_step_is_shown_without_any_query_parameter_and_starts_from_studio_defaults(self):
        config = SiteConfiguration.get_solo()
        config.watermark_opacity = 25
        config.watermark_density = 'sparse'
        config.watermark_text_size = 'small'
        config.watermark_extra_text = 'Studio Lumen'
        config.save()
        response = self.client.get(self.url)
        self.assertContains(response, 'name="watermark_placement"')
        self.assertContains(response, 'name="watermark_opacity"')
        self.assertContains(response, 'value="Studio Lumen"')
        self.assertContains(response, 'value="subtle" checked')
        self.assertFalse(response.context['watermark_locked'])

    def test_each_preset_gets_a_named_card(self):
        response = self.client.get(self.url)
        for key, name in [('subtle', 'Дискретен'), ('standard', 'Стандартен'), ('strong', 'Силен')]:
            self.assertContains(response, f'name="wmk_preset" value="{key}"')
            self.assertContains(response, f'<canvas data-preview="{key}"')
            self.assertContains(response, f'<span class="wmk-card-name">{name}</span>')

    def test_preview_gets_presets_and_factors_from_the_server_source(self):
        data = self.page_data(self.client.get(self.url))
        self.assertEqual(data['presets']['strong']['opacity'], 55)
        self.assertEqual(data['textSizeScale']['large'], 1.6)
        self.assertEqual(data['densitySpacing']['dense'], [1.5, 2.5])
        self.assertEqual(data['clients'][str(self.reservation.pk)], 'Maria Petrova')

    def test_a_resumed_draft_with_images_is_shown_read_only(self):
        gallery_id = self.create_draft().json()['gallery_id']
        Gallery.objects.filter(pk=gallery_id).update(watermark_opacity=20)
        self.send_chunk(gallery_id, [make_uploaded_jpeg('a.jpg')])
        response = self.client.get(self.url, {'reservation_id': self.reservation.pk})
        self.assertTrue(response.context['watermark_locked'])
        self.assertContains(response, 'изтрийте снимките')
        self.assertTrue(response.context['watermark_form'].fields['watermark_opacity'].disabled)
        self.assertEqual(response.context['watermark_form']['watermark_opacity'].value(), 20)
        draft = self.page_data(response)['drafts'][str(self.reservation.pk)]
        self.assertTrue(draft['locked'])
        self.assertEqual(draft['settings']['watermark_opacity'], 20)

    def test_a_resumed_draft_without_images_shows_its_settings_editable(self):
        gallery_id = self.create_draft().json()['gallery_id']
        Gallery.objects.filter(pk=gallery_id).update(watermark_opacity=20)
        response = self.client.get(self.url, {'reservation_id': self.reservation.pk})
        self.assertFalse(response.context['watermark_locked'])
        self.assertEqual(response.context['watermark_form']['watermark_opacity'].value(), 20)


class WatermarkFontTest(TestCase):
    def test_the_web_font_and_the_server_renderer_use_the_same_file(self):
        served = finders.find('fonts/DejaVuSans.ttf')
        self.assertIsNotNone(served)
        self.assertEqual(os.path.realpath(served), os.path.realpath(WATERMARK_FONT_PATH))
        self.assertTrue(os.path.exists(os.path.join(os.path.dirname(served), 'DejaVu-LICENSE')))
