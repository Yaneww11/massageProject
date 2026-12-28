from unittest.mock import patch

from django.core import mail
from django.core.management import call_command
from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from massageProject.main_app.models import Image, ImageProof, PhotoLabel, Reservation
from massageProject.main_app.tests.helpers import make_uploaded_jpeg
from massageProject.main_app.tests.proofing import test_add_proofing_images


@override_settings(IS_PHOTOGRAPHER_WEBSITE=True, LOCALE_PATHS=[])
class OfflineSelectionTest(test_add_proofing_images.AddProofingImagesTestBase):
    """The fixture reservation awaits review and holds one image the client marked."""

    def setUp(self):
        super().setUp()
        self.url = reverse('record_offline_selection', args=[self.reservation.pk])

    def _record(self, user=None, **data):
        self.client.force_login(user or self.specialist_user)
        return self.client.post(self.url, data)

    def _phase(self):
        self.reservation.refresh_from_db()
        return self.reservation.phase

    def test_moves_to_editing_discards_marks_and_sends_no_email(self):
        response = self._record(return_query='page=2')
        self.assertRedirects(response, reverse('profile_page') + '?page=2', fetch_redirect_response=False)
        self.assertEqual(self._phase(), Reservation.PHASE_EDITING)
        self.assertFalse(self.reservation.need_client_review)
        self.assertTrue(self.reservation.is_offline_selection)
        self.assertFalse(ImageProof.objects.exists())
        self.assertEqual(len(mail.outbox), 0)

    def test_purge_command_then_deletes_every_image(self):
        Image.objects.create(gallery=self.gallery, image=make_uploaded_jpeg('b.jpg'), order=1)
        self._record()
        self.assertEqual(self.gallery.images.count(), 2)
        call_command('purge_finalized_proofs', verbosity=0)
        self.assertEqual(self.gallery.images.count(), 0)
        self.reservation.refresh_from_db()
        self.assertTrue(self.reservation.is_offline_selection)

    def test_purge_runs_again_for_a_review_unlocked_after_a_purge(self):
        self.reservation.finalize_proofing()
        call_command('purge_finalized_proofs', verbosity=0)
        self.reservation.refresh_from_db()
        self.reservation.unlock_proofing()
        self._record()
        call_command('purge_finalized_proofs', verbosity=0)
        self.assertEqual(self.gallery.images.count(), 0)

    def test_staff_can_record(self):
        self._record(self.staff_user)
        self.assertEqual(self._phase(), Reservation.PHASE_EDITING)

    def test_other_specialist_and_client_are_forbidden(self):
        for user in (self.other_specialist_user, self.reservation.user):
            self.assertEqual(self._record(user).status_code, 403)
        self.assertEqual(self._phase(), Reservation.PHASE_AWAITING_REVIEW)

    def test_get_is_not_allowed(self):
        self.client.force_login(self.specialist_user)
        self.assertEqual(self.client.get(self.url).status_code, 405)

    def test_not_available_outside_photographer_mode(self):
        with override_settings(IS_PHOTOGRAPHER_WEBSITE=False):
            self.assertEqual(self._record().status_code, 404)

    def test_a_choice_the_client_already_finalized_is_kept(self):
        self.reservation.finalize_proofing()
        self._record()
        self.reservation.refresh_from_db()
        self.assertFalse(self.reservation.is_offline_selection)
        self.assertTrue(ImageProof.objects.get(image=self.existing).is_marked)

    def test_table_offers_the_action_and_flags_existing_marks(self):
        self.client.force_login(self.specialist_user)
        self.assertContains(self.client.get(reverse('profile_page')), f'data-action="{self.url}" data-has-client-input')
        ImageProof.objects.update(is_marked=False, comment='')
        response = self.client.get(reverse('profile_page'))
        self.assertContains(response, f'data-action="{self.url}"')
        self.assertNotContains(response, f'data-action="{self.url}" data-has-client-input')

    def test_comments_and_labels_alone_are_flagged_too(self):
        flagged = f'data-action="{self.url}" data-has-client-input'
        self.client.force_login(self.specialist_user)
        ImageProof.objects.update(is_marked=False)
        self.assertContains(self.client.get(reverse('profile_page')), flagged)
        ImageProof.objects.update(comment='')
        label = PhotoLabel.objects.create(gallery=self.gallery, name='prints')
        ImageProof.objects.get(image=self.existing).labels.add(label)
        self.assertContains(self.client.get(reverse('profile_page')), flagged)

    def test_client_finalizing_at_the_same_moment_is_refused(self):
        stale = Reservation.objects.get(pk=self.reservation.pk)
        self.reservation.record_offline_selection()
        self.client.force_login(self.reservation.user)
        with patch('massageProject.main_app.views._get_current_proofing_reservation', return_value=stale):
            response = self.client.post(reverse('photo_proofing_finalize'))
        self.assertEqual(response.status_code, 403)
        self.assertEqual(len(mail.outbox), 0)

    def test_client_edits_lock_the_reservation(self):
        label = PhotoLabel.objects.create(gallery=self.gallery, name='prints')
        self.client.force_login(self.reservation.user)
        for url in (
            reverse('photo_proofing_mark', args=[self.existing.pk]),
            reverse('photo_proofing_label', args=[self.existing.pk, label.pk]),
            reverse('photo_proofing_comment', args=[self.existing.pk]),
        ):
            with self.subTest(url=url), CaptureQueriesContext(connection) as queries:
                self.assertEqual(self.client.post(url).status_code, 200)
            self.assertTrue(any('FOR UPDATE' in q['sql'] for q in queries))

    def test_table_hides_marked_photos_only_for_an_offline_selection(self):
        marked_url = reverse('marked_photos', args=[self.reservation.pk])
        delivered_url = reverse('mark_finals_delivered', args=[self.reservation.pk])
        self._record()
        response = self.client.get(reverse('profile_page'))
        self.assertContains(response, delivered_url)
        self.assertNotContains(response, marked_url)
        self.assertNotContains(response, self.url)

        ImageProof.objects.create(image=self.existing, is_marked=True)
        self.assertContains(self.client.get(reverse('profile_page')), marked_url)

    def test_marked_photos_page_explains_the_empty_list(self):
        self._record()
        response = self.client.get(reverse('marked_photos', args=[self.reservation.pk]))
        self.assertContains(response, 'Клиентът е избрал снимките извън сайта.')
