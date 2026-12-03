import logging

from django.core.files.storage import default_storage
from django.db.models.signals import post_delete, pre_delete, pre_save
from django.dispatch import receiver
from django.contrib.auth import get_user_model
import sentry_sdk

from massageProject.main_app.models import Gallery, Reservation

logger = logging.getLogger(__name__)


@receiver(post_delete, sender=Reservation)
def delete_gallery_on_reservation_delete(sender, instance, **kwargs):
    """A reservation's gallery has no other owner, so it goes with the row.
    Only a real row delete triggers this; cancelling (status 'deleted') keeps it."""
    if instance.gallery_id:
        Gallery.objects.filter(pk=instance.gallery_id).delete()


UserModel = get_user_model()


@receiver(pre_save)
def delete_old_image_on_update(sender, instance, **kwargs):
    """
    Delete old image from GCS when a new image is uploaded or when image is removed
    """
    # Get all ImageField names for the model
    image_fields = []
    for field in instance._meta.fields:
        if field.__class__.__name__ == 'ImageField':
            image_fields.append(field.name)

    if not image_fields:
        return

    for field_name in image_fields:
        try:
            new_file = getattr(instance, field_name)
            old_file_path = get_old_file_path(instance, field_name)

            # Delete old file if:
            # 1. There's a new file and an old file, and they're different
            # 2. There's no new file but there's an old file (image was removed)
            if old_file_path and (
                    (new_file and new_file.name != old_file_path) or
                    (not new_file)
            ):
                delete_file_from_gcs(old_file_path)
        except Exception as e:
            sentry_sdk.capture_exception(e, extra={
                'model': sender.__name__,
                'field_name': field_name,
                'instance_pk': getattr(instance, 'pk', 'unknown'),
                'operation': 'delete_old_image_on_update',
                'new_file': getattr(new_file, 'name', 'unknown') if 'new_file' in locals() else 'unknown',
                'old_file_path': old_file_path if 'old_file_path' in locals() else 'unknown'
            })


@receiver(pre_delete)
def delete_image_on_model_delete(sender, instance, **kwargs):
    """
    Delete image from GCS when model instance is deleted
    """
    # Get all ImageField names for the model
    image_fields = []
    for field in instance._meta.fields:
        if field.__class__.__name__ == 'ImageField':
            image_fields.append(field.name)

    if not image_fields:
        return

    for field_name in image_fields:
        try:
            file_field = getattr(instance, field_name)
            if file_field:
                delete_file_from_gcs(file_field.name)
        except Exception as e:
            sentry_sdk.capture_exception(e, extra={
                'model': sender.__name__,
                'field_name': field_name,
                'instance_pk': getattr(instance, 'pk', 'unknown'),
                'operation': 'delete_image_on_model_delete',
                'file_field_name': getattr(file_field, 'name', 'unknown') if 'file_field' in locals() else 'unknown'
            })


def delete_file_from_gcs(file_path):
    """
    Delete a stored file through the configured storage backend.

    Goes through `default_storage` rather than a hand-rolled GCS client: that is
    one request instead of an exists()+delete() pair on a client rebuilt per
    file, and it reuses the backend's connection. Purging a finalised proofing
    gallery runs this a few hundred times in a row, which the old path could
    not do inside a request.
    """
    if not file_path or not file_path.strip():
        return

    try:
        default_storage.delete(file_path)
    except Exception as e:
        logger.warning('Could not delete stored file %s', file_path, exc_info=True)
        sentry_sdk.capture_exception(e, extra={
            'file_path': file_path,
            'operation': 'delete_file_from_gcs',
        })


def get_old_file_path(instance, field_name):
    """
    Get the old file path for a model instance field
    """
    try:
        if instance.pk:
            old_instance = instance.__class__.objects.get(pk=instance.pk)
            old_file = getattr(old_instance, field_name)
            if old_file:
                return old_file.name
    except instance.__class__.DoesNotExist:
        pass
    except Exception as e:
        sentry_sdk.capture_exception(e, extra={
            'model': instance.__class__.__name__,
            'field_name': field_name,
            'instance_pk': instance.pk,
            'operation': 'get_old_file_path'
        })
    return None
