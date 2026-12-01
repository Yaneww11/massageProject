import logging
import os

from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.core.management.base import BaseCommand
from django.db.models import Q
import sentry_sdk

from massageProject.main_app.models import Gallery, Image, Reservation
from massageProject.main_app.proof_derivative import (
    STANDARD_SETTINGS, client_identity, render_proof_derivative,
)

logger = logging.getLogger(__name__)

PROOF_DERIVATIVES_DIR = 'proof_derivatives'
RESERVATIONS_DIR = 'reservations'


class Command(BaseCommand):
    help = (
        'One-time move of every existing Proofing Gallery to watermarked copies only '
        '(ADR 0007). Each Image without a thumbnail gets a watermarked viewer copy and '
        'thumbnail (Reservation client, Standard preset), its row is pointed at them and '
        'only then is the original deleted. Re-running skips converted Images and clears '
        'anything a crash left behind under reservations/*/proofing/. Once every Image is '
        'converted, proof_derivatives/ is deleted. Deleting originals is irreversible: '
        'back up reservations/ first, and run it while no proofing upload is in progress.'
    )

    def add_arguments(self, parser):
        parser.add_argument(
            '--dry-run', action='store_true',
            help='List what would be converted and deleted without writing anything.',
        )

    def handle(self, *args, **options):
        dry_run = options['dry_run']
        pending = (
            Image.objects.filter(gallery__gallery_type=Gallery.TYPE_PROOFING)
            .filter(Q(thumbnail='') | Q(thumbnail__isnull=True))
            .select_related('gallery').order_by('gallery_id', 'order', 'pk')
        )

        converted = failed = skipped = 0
        reservations = {}
        for image in pending:
            reservation_id = image.gallery.reservation_id
            if reservation_id not in reservations:
                reservations[reservation_id] = (
                    Reservation.all_objects.select_related('user').filter(pk=reservation_id).first()
                    if reservation_id else None
                )
            reservation = reservations[reservation_id]
            if reservation is None:
                # No client to name in the watermark, and no client can see it.
                skipped += 1
                self.stdout.write(f'image {image.pk}: skipped, gallery {image.gallery_id} has no reservation')
                continue
            if dry_run:
                converted += 1
                self.stdout.write(f'image {image.pk}: would convert {image.image.name}')
                continue
            try:
                self._convert(image, client_identity(reservation.user, reservation))
                converted += 1
            except Exception as exc:
                # One Image at a time: a bad file must not abandon the rest.
                # Its row still points at the original, so the next run retries it.
                failed += 1
                self.stderr.write(f'image {image.pk}: failed ({exc})')
                logger.warning('Could not convert proofing image %s', image.pk, exc_info=True)
                sentry_sdk.capture_exception(exc, extra={
                    'image_pk': image.pk, 'operation': 'convert_proofing_to_watermarked',
                })

        leftovers = self._remove_unreferenced_proofing_files(dry_run)

        verb = 'would convert' if dry_run else 'converted'
        self.stdout.write(
            f'{verb} {converted} image(s), {failed} failed, {skipped} skipped, '
            f'{leftovers} leftover file(s) {"to delete" if dry_run else "deleted"}'
        )
        if failed:
            self.stdout.write(f'{PROOF_DERIVATIVES_DIR}/ kept: re-run once the failures are fixed')
        elif dry_run:
            self.stdout.write(f'would delete everything under {PROOF_DERIVATIVES_DIR}/')
        else:
            deleted = _delete_tree(PROOF_DERIVATIVES_DIR)
            self.stdout.write(f'deleted {deleted} file(s) under {PROOF_DERIVATIVES_DIR}/')

    def _convert(self, image, identity):
        original = image.image.name
        with image.image.open('rb') as source:
            derivative = render_proof_derivative(source, identity, STANDARD_SETTINGS)
        name = os.path.splitext(os.path.basename(original))[0] + '.webp'

        # Saved under new keys (storage never overwrites), so the original is
        # intact until the row points at the copies. save=False: no model
        # save, so neither the upload hook nor the delete-old-file signal runs.
        new_files = []
        try:
            image.thumbnail.save(name, ContentFile(derivative.thumbnail), save=False)
            new_files.append(image.thumbnail.name)
            image.image.save(name, ContentFile(derivative.viewer), save=False)
            new_files.append(image.image.name)
            self._point_image_at(image, derivative.size)
        except Exception:
            for new_file in new_files:
                default_storage.delete(new_file)
            raise
        default_storage.delete(original)

    def _point_image_at(self, image, size):
        width, height = size
        Image.objects.filter(pk=image.pk).update(
            image=image.image.name, thumbnail=image.thumbnail.name, width=width, height=height,
        )

    def _remove_unreferenced_proofing_files(self, dry_run):
        """Delete every file under reservations/*/proofing/ (and its thumbs/)
        that no Image points at: an original whose deletion a crash cut off,
        or copies saved before a crash reached the row update."""
        referenced = set()
        for image_name, thumbnail_name in Image.objects.filter(
            Q(image__startswith=f'{RESERVATIONS_DIR}/') | Q(thumbnail__startswith=f'{RESERVATIONS_DIR}/'),
        ).values_list('image', 'thumbnail'):
            referenced.update((image_name, thumbnail_name))

        removed = 0
        for reservation_folder in _listdir(RESERVATIONS_DIR)[0]:
            for subfolder in Gallery.RESERVATION_SUBFOLDERS.values():
                folder = f'{RESERVATIONS_DIR}/{reservation_folder}/{subfolder}'
                for directory in (folder, f'{folder}/thumbs'):
                    for filename in _listdir(directory)[1]:
                        path = f'{directory}/{filename}'
                        if path in referenced:
                            continue
                        removed += 1
                        if dry_run:
                            self.stdout.write(f'would delete leftover {path}')
                        else:
                            default_storage.delete(path)
                            self.stdout.write(f'deleted leftover {path}')
        return removed


def _listdir(path):
    try:
        return default_storage.listdir(path)
    except (FileNotFoundError, NotADirectoryError):
        return [], []


def _delete_tree(path):
    directories, filenames = _listdir(path)
    deleted = 0
    for filename in filenames:
        default_storage.delete(f'{path}/{filename}')
        deleted += 1
    for directory in directories:
        deleted += _delete_tree(f'{path}/{directory}')
    return deleted
