import html
import os
import re
from io import BytesIO

from PIL import Image as PILImage, ImageOps
from django.core.files.base import ContentFile
from django.db import models, transaction
from django.core.exceptions import ObjectDoesNotExist, ValidationError
from django.core.validators import (
    MaxLengthValidator, MaxValueValidator, MinValueValidator, RegexValidator,
)
from django.db.models import JSONField
from django.utils import timezone
from django.utils.html import strip_tags
from django.utils.translation import gettext_lazy as _
from datetime import datetime, timedelta

from massageProject.main_app import watermark
from massageProject.main_app.proof_derivative import client_identity, render_proof_derivative
from massageProject.main_app.theme import COLOR_PRESETS

class ServiceGroup(models.Model):
    name = models.CharField(
        max_length=100,
        verbose_name=_('Наименование'),
        help_text=_('Показва се като таб-категория на страницата с услуги.'),
    )
    order = models.PositiveSmallIntegerField(
        default=0,
        verbose_name=_('Ред'),
        help_text=_('Определя реда, в който категориите се показват на страницата с услуги.'),
    )

    class Meta:
        ordering = ['order']
        verbose_name = _('Група услуги')
        verbose_name_plural = _('Групи услуги')

    def __str__(self):
        return self.name


class WebPImageFieldsMixin:
    """Converts freshly-uploaded images in `webp_image_fields` to WebP on save."""
    WEBP_MAX_DIMENSION = 2560
    WEBP_QUALITY = 80
    webp_image_fields = ()

    def save(self, *args, **kwargs):
        # _committed is False only for a freshly assigned upload, never for a FieldFile
        # loaded from an existing row — this keeps re-saves of unrelated fields cheap.
        for field_name in self.webp_image_fields:
            field_file = getattr(self, field_name)
            if field_file and not field_file._committed:
                self.convert_image_field_to_webp(field_name)
        super().save(*args, **kwargs)

    def convert_image_field_to_webp(self, field_name):
        field_file = getattr(self, field_name)
        field_file.seek(0)
        with PILImage.open(field_file) as img:
            img = ImageOps.exif_transpose(img)
            if img.mode in ('RGBA', 'LA') or (img.mode == 'P' and 'transparency' in img.info):
                img = img.convert('RGBA')
            elif img.mode != 'RGB':
                img = img.convert('RGB')
            width, height = img.size
            longest = max(width, height)
            if longest > self.WEBP_MAX_DIMENSION:
                scale = self.WEBP_MAX_DIMENSION / longest
                img = img.resize(
                    (round(width * scale), round(height * scale)), PILImage.Resampling.LANCZOS,
                )
            buffer = BytesIO()
            img.save(buffer, format='WEBP', quality=self.WEBP_QUALITY)
            size = img.size
        new_name = os.path.splitext(field_file.name)[0] + '.webp'
        setattr(self, field_name, ContentFile(buffer.getvalue(), name=new_name))
        return size


class Service(WebPImageFieldsMixin, models.Model):
    webp_image_fields = ('image',)

    name = models.CharField(
        max_length=80,
        help_text=_(
            'Показва се в предпочитаните услуги на началната страница, на страницата с '
            'услуги и навсякъде в процеса на резервация.'
        ),
    )
    description = models.TextField(
        help_text=_(
            'Показва се разгънат (при клик "Научете повече" / върху картата) в '
            'предпочитаните услуги на началната страница и на страницата с услуги. '
            'Поддържа удебелен и наклонен текст, списъци и нови редове.'
        ),
    )
    price = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        help_text=_(
            'Показва се на страницата с услуги и в предпочитаните услуги на '
            'началната страница.'
        ),
    )
    duration_in_minutes = models.IntegerField(
        help_text=_(
            'Показва се на страницата с услуги и в предпочитаните услуги на '
            'началната страница; използва се и за изчисляване на '
            'свободните часове за резервация.'
        ),
    )
    short_description = models.CharField(
        max_length=255,
        help_text=_(
            'Кратък текст, показван в предпочитаните услуги на началната страница и '
            'във всяка карта на страницата с услуги.'
        ),
    )
    image = models.ImageField(
        upload_to='services/',
        help_text=_(
            'Показва се на картата в страницата с услуги и в предпочитаните услуги на '
            'началната страница. Ако е празно, се '
            'показва градиентен placeholder.'
        ),
        blank=True,
        null=True,
    )
    home_page = models.BooleanField(
        default=False,
        help_text=_(
            'Когато е отметнато, услугата се показва в секция "Предпочитани услуги" на '
            'началната страница (максимум 3).'
        ),
    )
    group = models.ForeignKey(
        'ServiceGroup',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='services',
        verbose_name=_('Група'),
        help_text=_('Определя под кой таб-категория е класирана услугата на страницата с услуги.'),
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _('Услуга')
        verbose_name_plural = _('Услуги')

    def clean(self):
        if self.home_page:
            qs = Service.objects.filter(home_page=True)
            if self.pk:
                qs = qs.exclude(pk=self.pk)
            if qs.count() >= 3:
                raise ValidationError({
                    'home_page': _('Можете да изберете най-много 3 предпочитани масажа.')
                })

    def __str__(self):
        return self.name

class Specialist(WebPImageFieldsMixin, models.Model):
    webp_image_fields = ('image',)
    name = models.CharField(
        max_length=255,
        help_text=_(
            'Показва се в селектора на терапевти на страницата за резервация и в '
            'профила на клиента (предстоящи/минали резервации).'
        ),
    )
    description = models.TextField(
        help_text=_('Показва се като кратко био в селектора на терапевти на страницата за резервация.'),
    )
    image = models.ImageField(upload_to='specialists/')
    phone_number = models.CharField(max_length=20)
    email = models.EmailField()
    user = models.OneToOneField(
        'accounts.CustomUser',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='specialist_profile',
    )

    class Meta:
        verbose_name = _('Терапевт')
        verbose_name_plural = _('Терапевти')

    def __str__(self):
        return self.name

class WorkingHours(models.Model):
    DAYS_OF_WEEK = [
        (0, 'Monday'), (1, 'Tuesday'), (2, 'Wednesday'),
        (3, 'Thursday'), (4, 'Friday'), (5, 'Saturday'), (6, 'Sunday'),
    ]
    specialist = models.ForeignKey(Specialist, on_delete=models.CASCADE, related_name='working_hours')
    day_of_week = models.IntegerField(choices=DAYS_OF_WEEK)
    start_time = models.TimeField(
        help_text=_(
            'Не се показва директно, но определя кои часове се предлагат на клиентите при '
            'резервация с този терапевт в този ден.'
        ),
    )
    end_time = models.TimeField(
        help_text=_(
            'Не се показва директно, но определя кои часове се предлагат на клиентите при '
            'резервация с този терапевт в този ден.'
        ),
    )

    class Meta:
        unique_together = ('specialist', 'day_of_week')
        verbose_name = _('Работно време')
        verbose_name_plural = _('Работно време')

    def __str__(self):
        return f"{self.specialist.name} - {self.get_day_of_week_display()}"

DESCRIPTION_LONG_THRESHOLD_CHARS = 500

class BusinessInfo(WebPImageFieldsMixin, models.Model):
    webp_image_fields = ('main_image',)
    name = models.CharField(
        max_length=255,
        help_text=_('Използва се като алтернативен текст (alt) на снимката на студиото в страница "За нас".'),
    )
    description = models.TextField(
        help_text=_('Показва се като основен текст в страница "За нас".'),
    )
    main_image = models.ImageField(
        upload_to='business/',
        help_text=_(
            'Снимката се показва в естествените си пропорции (без изрязване), с ограничена '
            'максимална ширина. За симетричен и професионален вид препоръчваме портретна или '
            'квадратна снимка (съотношение между 3:4 и 1:1), минимум 800px на по-късата страна. '
            'Много издължени (панорамни или тесни) снимки могат да изглеждат непропорционално до текста. '
            'Показва се като главна снимка в страница "За нас".'
        ),
    )
    address = models.CharField(
        max_length=255,
        help_text=_('Показва се в контактната карта в профила на клиента и в долния колонтитул (footer) на сайта.'),
    )
    phone = models.CharField(
        max_length=50,
        help_text=_(
            'Показва се в профила на клиента и в долния колонтитул (footer) на сайта '
            'като линк за обаждане. Показва се и в подканата за вход, която виждат '
            'клиенти, записали се по телефона.'
        ),
    )
    email_address = models.EmailField(
        help_text=_('Показва се в долния колонтитул (footer) на сайта като mailto линк.'),
    )
    facebook_link = models.URLField(
        null=True, blank=True,
        help_text=_('Показва се като социална икона в долния колонтитул (footer) на сайта.'),
    )
    instagram_link = models.URLField(
        null=True, blank=True,
        help_text=_('Показва се като социална икона в долния колонтитул (footer) на сайта.'),
    )
    tik_tok_link = models.URLField(
        null=True, blank=True,
        help_text=_('Показва се като социална икона в долния колонтитул (footer) на сайта.'),
    )
    stats = JSONField(
        default=dict,
        blank=True,
        help_text=_(
            'JSON обект с показатели (изберете кои да покажете, останалите се скриват): '
            '{"years_of_practice": "8+", "clients_served": "500+", "average_rating": "4.9", "certifications_count": "12"}. '
            'years_of_practice, clients_served и certifications_count се показват като карти с показатели в страница "За нас".'
        ),
    )
    credentials = JSONField(
        default=dict,
        blank=True,
        help_text=_(
            'JSON обект с два списъка — "training" и "recognition". Всеки елемент: title, subtitle, '
            'по избор year и description. Празен списък скрива съответната група. Пример: '
            '{"training": [{"title": "Шведски масаж", "subtitle": "Виенски институт", "year": "2019", "description": "..."}], "recognition": []}. '
            'Показва се като секция "Обучения/Признания" в страница "За нас".'
        ),
    )
    faq = JSONField(
        default=list,
        blank=True,
        help_text=_(
            'JSON списък от въпроси и отговори. Празен списък скрива секцията. Пример: '
            '[{"question": "Приемате ли без резервация?", "answer": "Не, само с предварителна резервация."}]. '
            'Показва се като разгъващ се списък с въпроси и отговори в страница "За нас".'
        ),
    )

    class Meta:
        verbose_name = _('Студио')
        verbose_name_plural = _('Студиа')

    def __str__(self):
        return self.name

    @property
    def is_description_long(self):
        return len(strip_tags(self.description or '')) > DESCRIPTION_LONG_THRESHOLD_CHARS

class Reservation(models.Model):
    STATUS_ACTIVE = 'active'
    STATUS_COMPLETED = 'completed'
    STATUS_NOSHOW = 'no_show'
    STATUS_DELETED = 'deleted'

    STATUS_CHOICES = [
        (STATUS_ACTIVE, _('Предстояща')),
        (STATUS_COMPLETED, _('Завършена')),
        (STATUS_NOSHOW, _('Не се е явил')),
        (STATUS_DELETED, _('Отказана')),
    ]

    # Derived photo-workflow phase (display-only, never stored) — see `phase` below.
    PHASE_FINALS_DELIVERED = 'finals_delivered'
    PHASE_EDITING = 'editing'
    PHASE_AWAITING_REVIEW = 'awaiting_review'
    PHASE_GALLERY_UPLOADED = 'gallery_uploaded'

    PHOTO_PHASE_CHOICES = [
        (PHASE_FINALS_DELIVERED, _('Финалите са доставени')),
        (PHASE_EDITING, _('В процес на обработка')),
        (PHASE_AWAITING_REVIEW, _('Изчаква преглед от клиента')),
        (PHASE_GALLERY_UPLOADED, _('Галерията е качена')),
    ]
    PHOTO_PHASE_LABELS = dict(PHOTO_PHASE_CHOICES)

    service = models.ForeignKey(
        Service,
        on_delete=models.CASCADE,
        related_name='reservations',
        help_text=_('Показва се в потвърждението на резервацията и в списъка с резервации в профила на клиента.'),
    )

    specialist = models.ForeignKey(
        Specialist,
        on_delete=models.CASCADE,
        related_name='reservations',
        help_text=_('Показва се в потвърждението на резервацията и в списъка с резервации в профила на клиента.'),
    )

    user = models.ForeignKey(
        'accounts.CustomUser',
        on_delete=models.CASCADE,
        related_name='reservations'
    )

    time = models.TimeField(
        help_text=_('Показва се в потвърждението на резервацията и в списъка с резервации в профила на клиента.'),
    )
    date = models.DateField(
        db_index=True,
        help_text=_('Показва се в потвърждението на резервацията и в списъка с резервации в профила на клиента.'),
    )
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default=STATUS_ACTIVE,
        db_index=True,
        help_text=_(
            'Определя дали резервацията се показва като предстояща или минала в профила на '
            'клиента (или изобщо не се показва, ако е отказана).'
        ),
    )
    updated_at = models.DateTimeField(auto_now=True)
    status_updated_at = models.DateTimeField(null=True, blank=True)
    status_updated_by = models.ForeignKey(
        'accounts.CustomUser',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='status_updates'
    )
    additional_text = models.TextField(
        default='', blank=True, max_length=500, validators=[MaxLengthValidator(500)],
        help_text=_('Показва се на клиента при преглед, редакция или отказ на резервацията му.'),
    )

    gallery = models.OneToOneField(
        "Gallery",
        on_delete=models.SET_NULL,
        related_name='reservations',
        null=True,
        blank=True,
    )

    finals_delivered_at = models.DateTimeField(
        null=True, blank=True,
        help_text=_(
            'Кога финалните снимки са предадени на клиента. Когато е попълнено, в профила '
            'на клиента, под съответната резервация, се показва редът „Финалните снимки са '
            'предадени на <дата>“, а в таблицата с резервации на специалиста и персонала '
            'резервацията се води като доставена и бутонът „Маркирай като предадени“ не се '
            'показва. Попълва се от този бутон, но може да се зададе или изчисти и на ръка '
            'тук. Може да се зададе само след като клиентът е финализирал прегледа на снимките си '
            'или е отбелязано, че е избрал снимките извън сайта.'
        ),
    )

    need_client_review = models.BooleanField(
        default=False,
        help_text=_(
            'Отбележете, когато галерията е готова и клиентът трябва да прегледа и '
            'маркира снимките си в профила си. Показва се на страницата за преглед на '
            'снимки в профила на клиента, докато отметката е включена — автоматично '
            'се изключва, след като клиентът финализира избора си или специалистът/персоналът '
            'отбележи „Клиентът избра извън сайта“ в таблицата с резервации. Докато е включена, '
            'в таблицата с резервации на специалиста и персонала до резервацията се '
            'показва бутонът „Преглед като клиент“, с който може да се види страницата '
            'за преглед на снимки така, както я вижда клиентът.'
        ),
    )

    send_user_notification_on_gallery_creation = models.BooleanField(
        default=False,
        help_text=_('Да бъде ли изпратено уведомление до клиента при създаване на галерия?')
    )

    proofing_finalized_at = models.DateTimeField(
        null=True, blank=True,
        help_text=_(
            'Кога клиентът е финализирал избора на снимки от страницата за преглед на '
            'снимки от резервацията си, или кога специалистът/персоналът е отбелязал „Клиентът '
            'избра извън сайта“. Докато е попълнено, клиентът вижда страницата '
            'като заключена за преглед.'
        ),
    )
    # Audit/internal: NULL means the finalised proofs are still waiting for the
    # purge_finalized_proofs command. Backfilled to proofing_finalized_at for
    # reservations that were already finalised when the purge was introduced,
    # so the command never sweeps that backlog.
    proofs_purged_at = models.DateTimeField(null=True, blank=True)
    # Custom Managers
    class ReservationQuerySet(models.QuerySet):
        def active(self):
            return self.filter(status='active').select_related('service', 'specialist')
        def past(self):
            return self.filter(status__in=['completed', 'no_show']).select_related('service', 'specialist')
        def deleted(self):
            return self.filter(status='deleted')

    class ReservationManager(models.Manager):
        def get_queryset(self):
            return Reservation.ReservationQuerySet(self.model, using=self._db).exclude(status='deleted')
        def active(self):
            return self.get_queryset().active()
        def past(self):
            return self.get_queryset().past()

    objects = ReservationManager()
    all_objects = models.Manager()

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Snapshot of the as-loaded values (set from DB via from_db(), or left
        # as the field defaults for a brand-new instance) so clean() can tell
        # a genuine reschedule/new booking apart from an edit to an unrelated
        # field on an already-valid active reservation.
        self._loaded_date = self.date
        self._loaded_time = self.time
        self._loaded_status = self.status
        self._loaded_specialist_id = self.specialist_id
        self._loaded_service_id = self.service_id
        self._loaded_finals_delivered_at = self.finals_delivered_at
        # Set by the admin's superuser-only "save without validation" button
        # to bypass full_clean() in both the admin form and save().
        self._skip_validation = False

    def full_clean(self, *args, **kwargs):
        if self._skip_validation:
            return
        super().full_clean(*args, **kwargs)

    @property
    def end_time(self):
        start_dt = datetime.combine(self.date, self.time)
        duration = timedelta(minutes=self.service.duration_in_minutes)
        return (start_dt + duration).time()

    def clean(self):
        # Delivery invariant applies to every reservation regardless of status
        # (finals are delivered for completed reservations, which the
        # early-returns below would otherwise skip past). Checked on
        # transition only (mirroring the `is_new_or_rescheduled` idiom below)
        # so that editing an unrelated field on an already-delivered
        # reservation — e.g. unlock_proofing() clearing proofing_finalized_at —
        # doesn't retroactively fail validation.
        finals_delivered_is_new_or_changed = (
            self.pk is None or self.finals_delivered_at != self._loaded_finals_delivered_at
        )
        if finals_delivered_is_new_or_changed and self.finals_delivered_at and not self.is_proofing_finalized:
            raise ValidationError({
                'finals_delivered_at': _(
                    'Финалните снимки могат да бъдат отбелязани като предадени само след като '
                    'клиентът е финализирал прегледа на снимките си.'
                )
            })

        if not all([self.service_id, self.specialist_id, self.date, self.time]):
            return

        if self.status != self.STATUS_ACTIVE:
            return

        start_dt = datetime.combine(self.date, self.time)
        duration = timedelta(minutes=self.service.duration_in_minutes)
        end_dt = start_dt + duration

        # 1. Lead time check (2 hours) — only for a new booking, a reschedule
        # (date/time changed), or a transition into active. Editing an
        # unrelated field on an already-active, already-valid reservation
        # shouldn't be blocked just because it's now within the lead time.
        is_new_or_rescheduled = (
            self.pk is None
            or self.date != self._loaded_date
            or self.time != self._loaded_time
            or self._loaded_status != self.STATUS_ACTIVE
        )
        if is_new_or_rescheduled:
            reservation_datetime = timezone.make_aware(start_dt)
            if reservation_datetime < timezone.now() + timedelta(hours=2):
                raise ValidationError(_("Резервация трябва да се направи поне 2 часа предварително."))

        # 2. Working hours check
        day = self.date.weekday()
        hours = self.specialist.working_hours.filter(day_of_week=day).first()
        if not hours:
            raise ValidationError(_("%(name)s не работи в този ден.") % {'name': self.specialist.name})

        # Compare full datetimes (not bare .time()) so a duration that pushes
        # the end past midnight is correctly detected as outside working
        # hours, instead of wrapping around to an early clock time.
        hours_start_dt = datetime.combine(self.date, hours.start_time)
        hours_end_dt = datetime.combine(self.date, hours.end_time)

        if start_dt < hours_start_dt or end_dt > hours_end_dt:
            raise ValidationError(
                _("Избраният час е извън работното време на %(name)s (%(start)s - %(end)s).") % {
                    'name': self.specialist.name,
                    'start': hours.start_time,
                    'end': hours.end_time,
                }
            )

        # Time Off — gated like the lead time check, so an unrelated edit on an
        # already-booked reservation isn't blocked by Time Off added later.
        # Switching specialist or service also moves the booking into a
        # different stretch of someone's time, so it counts as a reschedule.
        moved = (
            is_new_or_rescheduled
            or self.specialist_id != self._loaded_specialist_id
            or self.service_id != self._loaded_service_id
        )
        if moved and TimeOff.objects.filter(
            specialist_id=self.specialist_id,
            start__lt=timezone.make_aware(end_dt),
            end__gt=timezone.make_aware(start_dt),
        ).exists():
            raise ValidationError(_("%(name)s отсъства в избрания час.") % {'name': self.specialist.name})

        # 3. Overlap check
        existing_reservations = Reservation.objects.select_related('service').filter(
            specialist=self.specialist,
            date=self.date,
            status=self.STATUS_ACTIVE
        ).exclude(pk=self.pk)

        for res in existing_reservations:
            res_duration = timedelta(minutes=res.service.duration_in_minutes)
            res_start_dt = datetime.combine(res.date, res.time)
            res_end_dt = res_start_dt + res_duration

            # (StartA < EndB) and (EndA > StartB)
            if start_dt < res_end_dt and end_dt > res_start_dt:
                raise ValidationError(
                    _("Часът се застъпва с друга резервация за %(name)s.") % {'name': self.specialist.name}
                )

    def change_status(self, new_status, user=None):
        self.status = new_status
        self.status_updated_at = timezone.now()
        if user:
            self.status_updated_by = user
        self.save()

    @property
    def is_proofing_finalized(self):
        return self.proofing_finalized_at is not None

    def finalize_proofing(self):
        self.proofing_finalized_at = timezone.now()
        self.need_client_review = False
        self.save(update_fields=['proofing_finalized_at', 'need_client_review'])

    def record_offline_selection(self):
        """Close the review for a client who chose their photos outside the site.
        Any marks they left here are dropped, so purge_finalized_proofs() clears
        the whole gallery; proofs_purged_at is reset so that also happens for a
        review that was purged once and then unlocked."""
        with transaction.atomic():
            ImageProof.objects.filter(image__gallery_id=self.gallery_id).delete()
            self.proofs_purged_at = None
            self.save(update_fields=['proofs_purged_at'])
            self.finalize_proofing()

    @property
    def is_offline_selection(self):
        """Derived, not stored: a client cannot finalize without marking at
        least one Image, so a finalized gallery with no marks was closed by
        record_offline_selection()."""
        return bool(
            self.proofing_finalized_at and self.gallery_id
            and not ImageProof.objects.filter(image__gallery_id=self.gallery_id, is_marked=True).exists()
        )

    def unlock_proofing(self):
        self.proofing_finalized_at = None
        self.need_client_review = True
        self.save(update_fields=['proofing_finalized_at', 'need_client_review'])

    def _unmarked_proofs(self):
        if not self.gallery_id:
            return Image.objects.none()
        return Image.objects.filter(gallery_id=self.gallery_id).exclude(proof__is_marked=True)

    def unmarked_proof_count(self):
        return self._unmarked_proofs().count()

    def purge_finalized_proofs(self):
        """Drop the frames the client did not keep, so the reservation's bucket
        folder is left holding only their choice. Deleting the unmarked rows is
        what clears their storage: the pre_delete receivers in signals.py remove
        each stored file. Idempotent — a second run finds nothing left to
        delete. Returns the number of rows removed.

        Note this is one-way: unlock_proofing() still reopens the review, but
        only over the photos that survived.
        """
        unmarked = self._unmarked_proofs()
        _total, per_model = unmarked.delete()
        deleted = per_model.get(Image._meta.label, 0)
        purged_at = timezone.now()
        Reservation.all_objects.filter(pk=self.pk).update(proofs_purged_at=purged_at)
        self.proofs_purged_at = purged_at
        return deleted

    @property
    def is_finals_delivered(self):
        return self.finals_delivered_at is not None

    @property
    def is_future_date(self):
        return self.date > timezone.localdate()

    @property
    def phase(self):
        """Derived, not-stored photo-workflow stage, highest priority first.
        Falls through to the plain booking status once no photo workflow has
        started — this is what makes it safe to compute unconditionally
        regardless of photographer mode (see ADR 0004)."""
        if self.finals_delivered_at:
            return self.PHASE_FINALS_DELIVERED
        if self.proofing_finalized_at:
            return self.PHASE_EDITING
        if self.gallery_id and self.need_client_review:
            return self.PHASE_AWAITING_REVIEW
        if self.gallery_id:
            return self.PHASE_GALLERY_UPLOADED
        return self.status

    @property
    def phase_display(self):
        return self.PHOTO_PHASE_LABELS.get(self.phase, self.get_status_display())

    @classmethod
    def phase_query(cls, phase_value):
        """A Q object matching `phase_value` against the same priority order
        as the `phase` property, for filtering a queryset by phase (e.g. the
        specialist/staff reservations table's phase filter)."""
        if phase_value == cls.PHASE_FINALS_DELIVERED:
            return models.Q(finals_delivered_at__isnull=False)
        if phase_value == cls.PHASE_EDITING:
            return models.Q(finals_delivered_at__isnull=True, proofing_finalized_at__isnull=False)
        if phase_value == cls.PHASE_AWAITING_REVIEW:
            return models.Q(
                finals_delivered_at__isnull=True, proofing_finalized_at__isnull=True,
                gallery__isnull=False, need_client_review=True,
            )
        if phase_value == cls.PHASE_GALLERY_UPLOADED:
            return models.Q(
                finals_delivered_at__isnull=True, proofing_finalized_at__isnull=True,
                gallery__isnull=False, need_client_review=False,
            )
        if phase_value in dict(cls.STATUS_CHOICES):
            return models.Q(finals_delivered_at__isnull=True, gallery__isnull=True, status=phase_value)
        return None

    def save(self, *args, **kwargs):
        if self.status == self.STATUS_ACTIVE and self.specialist_id:
            with transaction.atomic():
                # Lock the specialist row so concurrent bookings for them serialize,
                # closing the check-then-save race in clean()'s overlap check.
                Specialist.objects.select_for_update().get(pk=self.specialist_id)
                self.full_clean()
                super().save(*args, **kwargs)
        else:
            self.full_clean()
            super().save(*args, **kwargs)
        # Re-snapshot so a second save() on this same in-memory instance (e.g.
        # unlock_proofing() called right after a delivery stamp) checks
        # transitions against what's now in the DB, not what was loaded at
        # __init__ time.
        self._loaded_finals_delivered_at = self.finals_delivered_at

    class Meta:
        verbose_name = _('Резервация')
        verbose_name_plural = _('Резервации')
        constraints = [
            models.UniqueConstraint(
                fields=['specialist', 'date', 'time'],
                condition=models.Q(status='active'),
                name='unique_active_reservation_slot',
            )
        ]
        permissions = [
            ('view_all_reservations', 'Can view all reservations across all specialists'),
            ('view_specialist_reservations', 'Can view own specialist reservations'),
        ]

    def __str__(self):
        return f"{self.service.name} - {self.date} {self.time.strftime('%H:%M')}"


class TimeOff(models.Model):
    specialist = models.ForeignKey(
        Specialist,
        on_delete=models.CASCADE,
        related_name='time_off',
        help_text=_('Показва се в секция „Отсъствия“ в профила на терапевта и на персонала.'),
    )
    start = models.DateTimeField(
        help_text=_(
            'Начало на отсъствието (на кръгъл час или половин час). Показва се в секция '
            '„Отсъствия“ в профила; часовете в този период не се предлагат на клиентите за резервация.'
        ),
    )
    end = models.DateTimeField(
        help_text=_(
            'Край на отсъствието (на кръгъл час или половин час). Показва се в секция '
            '„Отсъствия“ в профила; часовете в този период не се предлагат на клиентите за резервация.'
        ),
    )
    note = models.CharField(
        max_length=255,
        blank=True,
        default='',
        help_text=_(
            'Лична бележка — показва се само в секция „Отсъствия“ в профила на терапевта и '
            'на персонала, никога на клиентите.'
        ),
    )
    created_by = models.ForeignKey(
        'accounts.CustomUser',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='time_off_created',
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['start']
        verbose_name = _('Отсъствие')
        verbose_name_plural = _('Отсъствия')

    def clean(self):
        if not (self.specialist_id and self.start and self.end):
            return

        if self.end <= self.start:
            raise ValidationError(_('Краят на отсъствието трябва да е след началото.'))

        for moment in (self.start, self.end):
            if moment.minute not in (0, 30) or moment.second or moment.microsecond:
                raise ValidationError(_('Началото и краят трябва да са на кръгъл час или половин час.'))

        # Only on create: there is no edit, and an entry whose end has since
        # passed must stay re-savable (e.g. a note fix in the admin).
        if self.pk is None and self.end <= timezone.now():
            raise ValidationError(_('Краят на отсъствието трябва да е в бъдещето.'))

        candidates = Reservation.objects.select_related('service').filter(
            specialist_id=self.specialist_id,
            status=Reservation.STATUS_ACTIVE,
            date__range=(timezone.localtime(self.start).date(), timezone.localtime(self.end).date()),
        ).order_by('date', 'time')
        clashes = []
        for res in candidates:
            res_start = timezone.make_aware(datetime.combine(res.date, res.time))
            res_end = res_start + timedelta(minutes=res.service.duration_in_minutes)
            if res_start < self.end and res_end > self.start:
                clashes.append(f"{res.date:%d.%m.%Y} {res.time:%H:%M} ({res.service.name})")
        if clashes:
            raise ValidationError(
                _('Отсъствието се застъпва с активни резервации: %(clashes)s.') % {'clashes': '; '.join(clashes)}
            )

    def save(self, *args, **kwargs):
        with transaction.atomic():
            # Same lock as Reservation.save(), so a booking and a Time Off for
            # the same specialist can't both pass their clash checks at once.
            Specialist.objects.select_for_update().get(pk=self.specialist_id)
            self.full_clean()
            super().save(*args, **kwargs)

    @property
    def is_ongoing(self):
        return self.start <= timezone.now() < self.end

    @property
    def period_display(self):
        """"12.10.2026", "12.10.2026 - 16.10.2026" for whole days (as created
        with "all day"), "12.10.2026, 12:00 - 14:00" within one day, else the
        full start and end moments."""
        start, end = timezone.localtime(self.start), timezone.localtime(self.end)
        if start.time() == end.time() == datetime.min.time():
            last_day = (end - timedelta(days=1)).date()
            if last_day == start.date():
                return f"{start:%d.%m.%Y}"
            return f"{start:%d.%m.%Y} - {last_day:%d.%m.%Y}"
        if start.date() == end.date():
            return f"{start:%d.%m.%Y}, {start:%H:%M} - {end:%H:%M}"
        return f"{start:%d.%m.%Y %H:%M} - {end:%d.%m.%Y %H:%M}"

    def __str__(self):
        return f"{self.specialist.name}: {timezone.localtime(self.start):%d.%m.%Y %H:%M} - {timezone.localtime(self.end):%d.%m.%Y %H:%M}"

class Gallery(models.Model):
    TYPE_HOMEPAGE = 'homepage'
    TYPE_PROOFING = 'proofing'
    TYPE_ALBUM = 'album'
    TYPE_CHOICES = [
        (TYPE_HOMEPAGE, _('Начална страница')),
        (TYPE_PROOFING, _('Преглед на снимки')),
        (TYPE_ALBUM, _('Албум')),
    ]

    # The per-reservation bucket folder each gallery type is filed under.
    # Types absent from here have no reservation of their own and stay on the
    # shared `gallery/photos/` path.
    RESERVATION_SUBFOLDERS = {
        TYPE_PROOFING: 'proofing',
    }

    # A client session runs to a few hundred frames; a 400-slide homepage
    # carousel or album is a mistake, not a use case.
    IMAGE_CAPS = {
        TYPE_HOMEPAGE: 50,
        TYPE_ALBUM: 50,
        TYPE_PROOFING: 400,
    }

    gallery_type = models.CharField(
        max_length=20, choices=TYPE_CHOICES, default=TYPE_ALBUM,
        verbose_name=_('Тип галерия'),
        help_text=_(
            'Определя къде се показва тази галерия: "Начална страница" — секцията с '
            'галерия на началната страница (може да има само една); "Преглед на снимки" — '
            'снимки, свързани с преглед на резервация от клиента; "Албум" — показва се като '
            'самостоятелен албум на страницата с галерии.'
        ),
    )
    title = models.CharField(
        max_length=255, blank=True, verbose_name=_('Заглавие'),
        help_text=_(
            'За албуми: показва се като заглавие на албума на страницата с галерии и на '
            'собствената му страница (задължително за албуми). За началната страница: '
            'показва се като малък надпис над секцията с галерия.'
        ),
    )
    description = models.TextField(
        blank=True, verbose_name=_('Описание'),
        help_text=_(
            'За албуми: показва се на собствената страница на албума. За началната '
            'страница: показва се като заглавие на секцията с галерия.'
        ),
    )
    slug = models.SlugField(
        unique=True, null=True, blank=True, verbose_name=_('Slug'),
        help_text=_(
            'Използва се за изграждане на адреса (URL) на страницата на албума. '
            'Не се използва за другите типове галерии.'
        ),
    )
    order = models.PositiveIntegerField(
        default=0, verbose_name=_('Ред'),
        help_text=_('Определя реда, в който албумите се показват на страницата с галерии.'),
    )
    # SET_NULL, not CASCADE: this link outlives publishing, and Reservation is
    # hard-deletable in admin. Cascading would take the published gallery and
    # every image in it along with the reservation, which never used to happen.
    draft_reservation = models.ForeignKey(
        'Reservation', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='draft_galleries', verbose_name=_('Чернова към резервация'),
    )
    published_at = models.DateTimeField(
        null=True, blank=True, verbose_name=_('Публикувана на'),
    )

    # Watermark Settings (CONTEXT.md). Copied from the studio defaults when a
    # proofing Draft Gallery is created, then fixed once it has its first
    # Image: the stored Images were watermarked with them (ADR 0007).
    watermark_placement = models.CharField(
        max_length=10, choices=watermark.PLACEMENT_CHOICES,
        default=watermark.PRESETS[watermark.DEFAULT_PRESET]['placement'],
        verbose_name=_('Воден знак: разположение'),
        help_text=_(
            'Само за галерии за преглед на снимки: къде стои водният знак върху снимките, '
            'които клиентът вижда при прегледа. Не може да се променя, след като в '
            'галерията има качени снимки.'
            ' Избира се в стъпка „Воден знак“ на страницата за качване на галерия за преглед.'
        ),
    )
    watermark_density = models.CharField(
        max_length=10, choices=watermark.DENSITY_CHOICES,
        default=watermark.PRESETS[watermark.DEFAULT_PRESET]['density'],
        verbose_name=_('Воден знак: гъстота'),
        help_text=_(
            'Само за галерии за преглед на снимки: колко често се повтаря водният знак, '
            'когато е "По цялата снимка". Не може да се променя, след като в галерията '
            'има качени снимки.'
            ' Избира се в стъпка „Воден знак“ на страницата за качване на галерия за преглед.'
        ),
    )
    watermark_text_size = models.CharField(
        max_length=10, choices=watermark.TEXT_SIZE_CHOICES,
        default=watermark.PRESETS[watermark.DEFAULT_PRESET]['text_size'],
        verbose_name=_('Воден знак: размер на текста'),
        help_text=_(
            'Само за галерии за преглед на снимки: колко голям е текстът на водния знак. '
            'Не може да се променя, след като в галерията има качени снимки.'
            ' Избира се в стъпка „Воден знак“ на страницата за качване на галерия за преглед.'
        ),
    )
    watermark_opacity = models.PositiveSmallIntegerField(
        default=watermark.PRESETS[watermark.DEFAULT_PRESET]['opacity'],
        validators=[
            MinValueValidator(watermark.OPACITY_MIN), MaxValueValidator(watermark.OPACITY_MAX),
        ],
        verbose_name=_('Воден знак: плътност (%)'),
        help_text=_(
            'Само за галерии за преглед на снимки: колко ясно се вижда водният знак — от '
            '10 (едва се вижда) до 60 (силно изпъква). Не може да се променя, след като '
            'в галерията има качени снимки.'
            ' Избира се в стъпка „Воден знак“ на страницата за качване на галерия за преглед.'
        ),
    )
    watermark_max_size = models.PositiveSmallIntegerField(
        choices=watermark.MAX_SIZE_CHOICES, default=watermark.DEFAULT_MAX_SIZE,
        verbose_name=_('Най-голям размер за клиента'),
        help_text=_(
            'Само за галерии за преглед на снимки: най-голямата дължина на страната (в '
            'пиксели), с която клиентът вижда снимките при прегледа. Не може да се '
            'променя, след като в галерията има качени снимки.'
            ' Избира се в стъпка „Воден знак“ на страницата за качване на галерия за преглед.'
        ),
    )
    watermark_extra_text = models.CharField(
        max_length=watermark.EXTRA_TEXT_MAX_LENGTH, blank=True,
        verbose_name=_('Воден знак: допълнителен текст'),
        help_text=_(
            'Само за галерии за преглед на снимки: кратък текст (до 40 знака), изписан '
            'след името на клиента във водния знак. Не може да се променя, след като в '
            'галерията има качени снимки.'
            ' Избира се в стъпка „Воден знак“ на страницата за качване на галерия за преглед.'
        ),
    )

    class Meta:
        ordering = ['order']
        verbose_name = _('Галерия')
        verbose_name_plural = _('Галерии')

    def clean(self):
        if self.gallery_type == self.TYPE_HOMEPAGE:
            qs = Gallery.objects.filter(gallery_type=self.TYPE_HOMEPAGE)
            if self.pk:
                qs = qs.exclude(pk=self.pk)
            if qs.exists():
                raise ValidationError({
                    'gallery_type': _('Може да има само една галерия от тип "Начална страница".')
                })
        if self.gallery_type == self.TYPE_ALBUM and not self.title:
            raise ValidationError({'title': _('Заглавието е задължително за галерии от тип "Албум".')})
        self._validate_watermark_settings_locked()

    def _validate_watermark_settings_locked(self):
        if not self.pk or not self.images.exists():
            return
        stored = Gallery.objects.filter(pk=self.pk).values(*watermark.SETTING_FIELDS).first()
        if stored is None:
            return
        message = _(
            'Настройките на водния знак не могат да се променят, след като в галерията има '
            'снимки. Изтрийте снимките и ги качете отново.'
        )
        changed = {
            field: message for field, value in stored.items() if getattr(self, field) != value
        }
        if changed:
            raise ValidationError(changed)

    def __str__(self):
        if self.gallery_type == self.TYPE_HOMEPAGE and hasattr(self, 'home_page'):
            return f"{_('Галерия')} - {self.home_page.brand_name_plain}"
        return self.title or f"{_('Галерия')} {self.id}"

    @property
    def reservation_id(self):
        """The reservation this gallery belongs to, published link first and the
        draft link as the fallback — an upload happens while the gallery is
        still a draft, before `Reservation.gallery` points at it."""
        try:
            return self.reservations.pk
        except ObjectDoesNotExist:
            return self.draft_reservation_id

    @property
    def cover(self):
        return self.images.order_by('order').first()

    @property
    def photo_count(self):
        return self.images.count()

    @property
    def image_cap(self):
        return self.IMAGE_CAPS[self.gallery_type]

    @property
    def is_published(self):
        return self.published_at is not None


def gallery_image_upload_to(instance, filename):
    """Reservation galleries get a folder of their own, so the photographer can
    see one client's shoot as one folder in the bucket — and so that folder
    holds nothing but the frames the client kept once the unmarked ones are
    purged at finalisation. Everything else (homepage, albums) stays on the
    shared path it has always used.

    Runs on the very first save, when `instance.pk` is still None, so the key
    can only be derived from the gallery — which is always assigned by then.
    """
    subfolder = Gallery.RESERVATION_SUBFOLDERS.get(instance.gallery.gallery_type)
    reservation_id = instance.gallery.reservation_id if subfolder else None
    if reservation_id is None:
        return f'gallery/photos/{filename}'
    return f'reservations/{reservation_id}/{subfolder}/{filename}'


def proof_thumbnail_upload_to(instance, filename):
    """A Proof Derivative's grid thumbnail sits in `thumbs/` beside the
    viewer copy, under the same base name."""
    folder = os.path.dirname(gallery_image_upload_to(instance, filename))
    return f'{folder}/thumbs/{filename}'


class Image(WebPImageFieldsMixin, models.Model):
    CROP_TOP = 'top'
    CROP_CENTER = 'center'
    CROP_BOTTOM = 'bottom'
    CROP_CHOICES = [
        (CROP_TOP, _('Горе')),
        (CROP_CENTER, _('В центъра')),
        (CROP_BOTTOM, _('Долу')),
    ]

    MIN_DIMENSION = 600
    webp_image_fields = ('image',)

    gallery = models.ForeignKey(
        'Gallery', on_delete=models.CASCADE, related_name='images',
        verbose_name=_('Галерия'),
    )
    image = models.ImageField(
        upload_to=gallery_image_upload_to,
        help_text=_(
            'Показва се в секцията с галерия на началната страница, или на страницата на '
            'албума (и като корична снимка на албума на страницата с галерии, ако е '
            'първата по ред). Оразмерява се и се компресира автоматично при качване — '
            'няма нужда снимката да бъде обработена предварително.'
        ),
    )
    crop_position = models.CharField(
        max_length=10, choices=CROP_CHOICES, default=CROP_CENTER,
        verbose_name=_('Позиция при изрязване'),
        help_text=_(
            'Определя коя част от снимката да остане видима, когато тя бъде изрязана да '
            'пасне на рамка — в секцията с галерия и началния банер на началната страница, '
            'и в плочките на страницата с галерии. Използвайте, ако важната част от '
            'снимката е отрязана при показването й.'
        ),
    )
    alt_text = models.CharField(
        max_length=255, blank=True,
        help_text=_('Използва се като алтернативен текст (alt) за тази снимка.'),
    )
    # Proofing Galleries only: the watermarked grid thumbnail stored next to
    # the watermarked viewer copy in `image` (ADR 0007). Empty elsewhere, and
    # on proofing Images uploaded before watermarking moved to upload time.
    thumbnail = models.ImageField(
        upload_to=proof_thumbnail_upload_to, blank=True, editable=False,
        help_text=_(
            'Само за галерии за преглед на снимки: умалено копие с воден знак, което се '
            'показва в мрежата от снимки на страницата за преглед на снимки на клиента, в '
            '„Преглед като клиент“ и на страницата „Маркирани снимки“. Създава се '
            'автоматично при качване.'
        ),
    )
    # Dimensions of the stored WebP file, filled by convert_image_field_to_webp().
    width = models.PositiveIntegerField(null=True, blank=True, editable=False)
    height = models.PositiveIntegerField(null=True, blank=True, editable=False)
    # convert_image_field_to_webp() rewrites `image.name` to .webp and the
    # stored size becomes the WebP size, so a resumed upload has nothing left
    # to recognise an already-uploaded file by unless it is captured here.
    source_name = models.CharField(
        max_length=255, blank=True, verbose_name=_('Име на файла при качване'),
        help_text=_(
            'Показва се под всяка снимка на страницата „Маркирани снимки“ и се използва '
            'като име на файла при изтегляне (единично и в ZIP), за да намерите снимката '
            'на своя компютър.'
        ),
    )
    source_size = models.PositiveBigIntegerField(null=True, blank=True, verbose_name=_('Размер при качване'))
    order = models.PositiveIntegerField(
        default=0, verbose_name=_('Ред'),
        help_text=_(
            'Определя реда, в който снимките се показват в галерията/албума, и коя се '
            'използва като корична (първата по ред).'
        ),
    )

    class Meta:
        ordering = ['order']
        verbose_name = _('Изображение')
        verbose_name_plural = _('Изображения')

    def __str__(self):
        return self.alt_text or f"Снимка {self.order}"

    @property
    def original_name(self):
        """The file name the photographer uploaded; images uploaded before
        `source_name` existed fall back to the stored file name."""
        return self.source_name or os.path.basename(self.image.name)

    @property
    def download_name(self):
        """`original_name` with the stored file's extension, since the stored
        file (e.g. a WebP) is what gets downloaded."""
        stem = os.path.splitext(self.original_name)[0]
        return stem + os.path.splitext(self.image.name)[1]

    def convert_image_field_to_webp(self, field_name):
        if self.gallery.gallery_type == Gallery.TYPE_PROOFING:
            size = self._replace_with_proof_derivative()
        else:
            size = super().convert_image_field_to_webp(field_name)
        # Set explicitly rather than via ImageField(width_field=...): that binding
        # reads the file on every load of a row whose dimensions are still NULL.
        self.width, self.height = size
        return size

    def _replace_with_proof_derivative(self):
        """Swap the fresh upload for its watermarked viewer copy and thumbnail,
        so the original is never written to storage (ADR 0007). A file Pillow
        cannot decode raises ValidationError, failing just this Image."""
        reservation = (
            Reservation.all_objects.select_related('user')
            .filter(pk=self.gallery.reservation_id).first()
        )
        if reservation is None:
            raise ValidationError({'image': _(
                'Галерията за преглед на снимки няма резервация, затова снимките не '
                'могат да получат воден знак.'
            )})
        self.image.seek(0)
        try:
            derivative = render_proof_derivative(
                self.image, client_identity(reservation.user, reservation),
                watermark.settings_of(self.gallery),
            )
        except (OSError, SyntaxError, ValueError, PILImage.DecompressionBombError):
            # OSError covers UnidentifiedImageError and truncated data.
            raise ValidationError({'image': _('Снимката не може да бъде прочетена.')})
        name = os.path.splitext(os.path.basename(self.image.name))[0] + '.webp'
        self.image = ContentFile(derivative.viewer, name=name)
        self.thumbnail = ContentFile(derivative.thumbnail, name=name)
        return derivative.size

    def clean(self):
        super().clean()
        if self.image and not self.image._committed:
            self.image.seek(0)
            with PILImage.open(self.image) as img:
                width, height = img.size
            self.image.seek(0)
            if min(width, height) < self.MIN_DIMENSION:
                raise ValidationError({
                    'image': _(
                        'Снимката е твърде малка (%(width)dx%(height)d px). '
                        'Минималният размер е %(min)dpx от по-късата страна.'
                    ) % {'width': width, 'height': height, 'min': self.MIN_DIMENSION}
                })


class PhotoLabel(models.Model):
    gallery = models.ForeignKey(
        Gallery, on_delete=models.CASCADE, related_name='photo_labels',
        verbose_name=_('Галерия'),
    )
    name = models.CharField(
        max_length=100, verbose_name=_('Име'),
        help_text=_(
            'Името на етикета, който клиентът вижда и може да прикачи към снимки при '
            'преглед на снимките от своята резервация. Показва се и на специалиста в '
            'изгледа "Маркирани снимки".'
        ),
    )
    order = models.PositiveIntegerField(
        default=0, verbose_name=_('Ред'),
        help_text=_(
            'Определя реда, в който етикетите се показват на клиента при преглед на '
            'снимките от своята резервация.'
        ),
    )

    class Meta:
        ordering = ['order']
        verbose_name = _('Етикет за преглед на снимки')
        verbose_name_plural = _('Етикети за преглед на снимки')

    def __str__(self):
        return self.name


class ImageProof(models.Model):
    image = models.OneToOneField(Image, on_delete=models.CASCADE, related_name='proof')
    is_marked = models.BooleanField(
        default=False,
        help_text=_(
            'Дали клиентът е маркирал тази снимка като любима при преглед на '
            'снимките от своята резервация.'
        ),
    )
    comment = models.TextField(
        blank=True, default='', validators=[MaxLengthValidator(2000)],
        help_text=_(
            'Забележка или коментар, което клиентът е написал за тази снимка при преглед на '
            'снимките от своята резервация.'
        ),
    )
    labels = models.ManyToManyField(
        PhotoLabel, blank=True, related_name='images',
        help_text=_(
            'Етикетите, които клиентът е избрал за тази снимка при преглед на '
            'снимките от своята резервация.'
        ),
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _('Избор на клиент за снимка')
        verbose_name_plural = _('Избори на клиенти за снимки')

    def __str__(self):
        return f'ImageProof({self.image_id})'


class HomePage(WebPImageFieldsMixin, models.Model):
    brand_name = models.TextField(
        help_text=_(
            'Показва се като име на сайта в началния банер, в алтернативния текст (alt) на '
            'логото в горния колонтитул, в реда за авторски права в долния колонтитул '
            '(footer), както и в имейлите до клиентите (кодове за резервация, смяна на парола). '
            'В началния банер и в долния колонтитул поддържа удебелен и наклонен текст и нов ред; '
            'навсякъде другаде се показва като обикновен текст.'
        ),
    )
    description = models.TextField(
        help_text=_('Показва се като подзаглавие в началния банер на началната страница.'),
    )
    logo = models.ImageField(
        upload_to='branding/', null=True, blank=True,
        help_text=_('Показва се като лого в горния колонтитул на сайта.'),
    )
    gallery = models.OneToOneField(
        Gallery,
        on_delete=models.CASCADE,
        related_name='home_page'
    )
    privacy_policy_content = models.TextField(
        null=True, blank=True,
        help_text=_('Показва се изцяло на страницата "Политика за поверителност".'),
    )
    footer_tagline = models.TextField(
        blank=True,
        help_text=_('Показва се като кратък текст (tagline) в долния колонтитул (footer) на сайта.'),
    )

    class Meta:
        verbose_name = _('Начална страница')
        verbose_name_plural = _('Начални страници')

    def save(self, *args, **kwargs):
        if not self.pk and HomePage.objects.exists():
            return
        super().save(*args, **kwargs)

    @classmethod
    def get_solo(cls):
        obj, created = cls.objects.get_or_create(
            pk=1,
            defaults={
                'brand_name': 'Relax & Health',
                'description': 'Welcome to our studio.',
                'gallery': Gallery.objects.create,
            }
        )
        return obj

    @property
    def brand_name_plain(self):
        text = re.sub(r'<(?:br|/p|/div|/h[1-6]|/li)[^>]*>', ' ', self.brand_name or '')
        return ' '.join(html.unescape(strip_tags(text)).split())

    def __str__(self):
        return self.brand_name_plain


class BusinessWorkingHours(models.Model):
    home_page = models.ForeignKey(
        HomePage,
        on_delete=models.CASCADE,
        related_name='business_working_hours',
    )
    day_label = models.CharField(
        max_length=100,
        verbose_name=_('Ден / период'),
        help_text=_(
            'напр. "Понеделник до Петък". Показва се в списъка "Работно време" на началната '
            'страница и в профила на клиента.'
        ),
    )
    hours = models.CharField(
        max_length=50,
        blank=True,
        verbose_name=_('Часове'),
        help_text=_(
            'напр. "9:00 - 18:00" — оставете празно за "Почивен ден". Показва се в списъка '
            '"Работно време" на началната страница и в профила на клиента.'
        ),
    )
    order = models.PositiveSmallIntegerField(
        default=0, verbose_name=_('Ред'),
        help_text=_('Определя реда, в който тези редове се показват.'),
    )

    class Meta:
        ordering = ['order']
        verbose_name = _('Работно време на студиото')
        verbose_name_plural = _('Работно време на студиото')

    def __str__(self):
        return f"{self.day_label}: {self.hours or _('Почивен ден')}"


class Comment(models.Model):
    user = models.ForeignKey(
        'accounts.CustomUser',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
    )

    reservation = models.ForeignKey(
        'Reservation',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='comments',
        verbose_name=_('резервация'),
    )

    author = models.CharField(
        max_length=100,
        null=True,
        blank=True,
        help_text=_('Показва се като име на автора в секцията с отзиви на началната страница и на страницата с всички отзиви.'),
    )

    content = models.TextField(
        max_length=2000, validators=[MaxLengthValidator(2000)],
        help_text=_('Показва се като текст на отзива в секцията с отзиви на началната страница и на страницата с всички отзиви.'),
    )

    rating = models.IntegerField(
        default=5,
        help_text=_('Показва се като звезден рейтинг в секцията с отзиви на началната страница.'),
    )

    created_at = models.DateTimeField(
        auto_now_add=True,
        help_text=_('Показва се като дата на отзива на страницата с всички отзиви.'),
    )

    is_reviewed = models.BooleanField(
        default=False,
        db_index=True,
        help_text=_(
            'Трябва да е отметнато, за да се показва този отзив публично в секцията с отзиви '
            'на началната страница и на страницата с всички отзиви.'
        ),
    )

    class Meta:
        verbose_name = _('Коментар')
        verbose_name_plural = _('Коментари')

    def __str__(self):
        return f"{self.display_name} - {self.created_at.strftime('%d.%m.%Y')}"

    @property
    def display_name(self):
        if self.author:
            return self.author
        if self.user_id:
            return self.user.get_full_name() or self.user.phone_number or self.user.email
        return 'Клиент'


_HEX_COLOR_VALIDATOR = RegexValidator(
    regex=r'^#[0-9A-Fa-f]{6}$',
    message=_('Въведете валиден HEX цвят, напр. #4A3728.'),
)


class SiteConfiguration(models.Model):
    FONT_PAIR_CHOICES = [
        ('playfair_montserrat', _('Playfair Display + Montserrat')),
        ('cormorant_lato', _('Cormorant Garamond + Lato')),
        ('poppins_opensans', _('Poppins + Open Sans')),
        ('merriweather_sourcesans', _('Merriweather + Source Sans 3')),
        ('raleway_roboto', _('Raleway + Roboto')),
        ('yeseva_ptsans', _('Yeseva One + PT Sans')),
        ('alegreya_alegreyasans', _('Alegreya + Alegreya Sans')),
        ('cormorant_ptsans', _('Cormorant Garamond + PT Sans')),
        ('philosopher_manrope', _('Philosopher + Manrope')),
        ('oldstandard_nunitosans', _('Old Standard TT + Nunito Sans')),
    ]

    STYLE_PRESET_CHOICES = [
        ('soft', _('Мек (текущи radius и сенки)')),
        ('sharp', _('Остър (минимални radius, плоски сенки)')),
        ('round', _('Заоблен (pill бутони, големи radius)')),
    ]

    HERO_VARIANT_CHOICES = [
        ('split', _('Split — текст и снимка една до друга')),
        ('carousel', _('Carousel — въртяща се галерия')),
        ('fullbleed', _('Fullbleed — снимка на цяла ширина')),
    ]

    COLOR_PRESET_CHOICES = [('custom', _('Персонализирано'))] + [
        (key, preset['label']) for key, preset in COLOR_PRESETS.items()
    ]

    color_preset = models.CharField(
        max_length=30, choices=COLOR_PRESET_CHOICES, default='gallery_black', blank=True,
        verbose_name=_('Готова цветова комбинация'),
        help_text=_(
            'Изберете готова цветова комбинация, за да зададете наведнъж всички цветове по-долу. '
            'Прилага се на всички страници на сайта.'
        ),
    )

    primary_color = models.CharField(
        max_length=7, default='#EDEAE4', validators=[_HEX_COLOR_VALIDATOR],
        verbose_name=_('Основен цвят'),
        help_text=_('Цвят по цялата тема на сайта, използван на всички страници.'),
    )
    primary_light_color = models.CharField(
        max_length=7, default='#FFFFFF', validators=[_HEX_COLOR_VALIDATOR],
        verbose_name=_('Основен цвят (светъл)'),
        help_text=_('Цвят по цялата тема на сайта, използван на всички страници.'),
    )
    secondary_color = models.CharField(
        max_length=7, default='#A8A8A4', validators=[_HEX_COLOR_VALIDATOR],
        verbose_name=_('Вторичен цвят'),
        help_text=_('Цвят по цялата тема на сайта, използван на всички страници.'),
    )
    accent_color = models.CharField(
        max_length=7, default='#C89B6A', validators=[_HEX_COLOR_VALIDATOR],
        verbose_name=_('Акцентен цвят'),
        help_text=_('Цвят по цялата тема на сайта, използван на всички страници.'),
    )
    background_color = models.CharField(
        max_length=7, default='#0A0A0B', validators=[_HEX_COLOR_VALIDATOR],
        verbose_name=_('Фон'),
        help_text=_('Цвят по цялата тема на сайта, използван на всички страници.'),
    )
    text_color = models.CharField(
        max_length=7, default='#F2F2F0', validators=[_HEX_COLOR_VALIDATOR],
        verbose_name=_('Текст'),
        help_text=_('Цвят по цялата тема на сайта, използван на всички страници.'),
    )
    text_muted_color = models.CharField(
        max_length=7, default='#A3A3A0', validators=[_HEX_COLOR_VALIDATOR],
        verbose_name=_('Текст (приглушен)'),
        help_text=_('Цвят по цялата тема на сайта, използван на всички страници.'),
    )
    border_color = models.CharField(
        max_length=7, default='#2B2B2F', validators=[_HEX_COLOR_VALIDATOR],
        verbose_name=_('Цвят на рамки'),
        help_text=_('Цвят по цялата тема на сайта, използван на всички страници.'),
    )
    surface_sunken_color = models.CharField(
        max_length=7, default='#060607', validators=[_HEX_COLOR_VALIDATOR],
        verbose_name=_('Фон (вдълбан)'),
        help_text=_(
            'Фон на тъмните ленти по страниците — секцията с галерията на началната '
            'страница, страницата с галерията, лентата със статистики в "За нас", '
            'долния колонтитул и заетите часове в календара за резервация.'
        ),
    )
    surface_paper_color = models.CharField(
        max_length=7, default='#141416', validators=[_HEX_COLOR_VALIDATOR],
        verbose_name=_('Фон (карти и панели)'),
        help_text=_(
            'Фон на картите, панелите и полетата за въвеждане — горното меню, '
            'началната страница, галерията, формата за резервация, профила на '
            'клиента и прегледа на снимки.'
        ),
    )
    surface_raised_color = models.CharField(
        max_length=7, default='#1D1D20', validators=[_HEX_COLOR_VALIDATOR],
        verbose_name=_('Фон (при посочване)'),
        help_text=_(
            'Фон на изскачащите прозорци за вход и за отзив, както и на плочките със '
            'специалисти и дните в календара, когато мишката е върху тях.'
        ),
    )
    active_bg_color = models.CharField(
        max_length=7, default='#FFFFFF', validators=[_HEX_COLOR_VALIDATOR],
        verbose_name=_('Фон (активен таб и основен бутон)'),
        help_text=_(
            'Фон на активния таб за филтриране по категория и на основния бутон '
            '"Резервирай" в страницата с услуги.'
        ),
    )

    email_logo = models.ImageField(
        upload_to='branding/', null=True, blank=True,
        verbose_name=_('Лого за имейлите'),
        help_text=_(
            'Показва се в горната част на всички имейли до клиентите (код за вход, '
            'смяна на паролата, готова галерия, финални снимки). Ако е празно, вместо '
            'лого се изписва името на сайта. Препоръчителна ширина до 320px.'
        ),
    )
    email_reply_to = models.EmailField(
        blank=True,
        verbose_name=_('Имейл за отговори'),
        help_text=_(
            'Адресът, на който пристигат отговорите, когато клиент натисне "Отговор" '
            'на имейл от сайта. Ако е празно, отговорите отиват на адреса, от който '
            'се изпращат имейлите.'
        ),
    )
    email_signature = models.CharField(
        max_length=200, blank=True,
        verbose_name=_('Подпис в имейлите'),
        help_text=_(
            'Кратък завършващ ред, който се показва след основния текст на всички '
            'имейли до клиентите — например "С поздрави, екипът на студиото".'
        ),
    )

    font_pair = models.CharField(
        max_length=30, choices=FONT_PAIR_CHOICES, default='playfair_montserrat',
        verbose_name=_('Двойка шрифтове'),
        help_text=_('Шрифт по цялата тема на сайта, използван на всички страници.'),
    )
    style_preset = models.CharField(
        max_length=10, choices=STYLE_PRESET_CHOICES, default='soft',
        verbose_name=_('Стил (форми и сенки)'),
        help_text=_('Стил на форми и сенки (заобляне на ъгли, бутони, карти) по цялата тема на сайта.'),
    )
    hero_variant = models.CharField(
        max_length=10, choices=HERO_VARIANT_CHOICES, default='split',
        verbose_name=_('Начален банер'),
        help_text=_('Определя кой изглед на банера се използва на началната страница.'),
    )

    service_singular = models.CharField(
        max_length=50, default='услуга', verbose_name=_('Услуга (ед. число)'),
        help_text=_('Използва се навсякъде, където сайтът се обръща към "услуга" — напр. страницата за резервация и профила на клиента.'),
    )
    service_plural = models.CharField(
        max_length=50, default='услуги', verbose_name=_('Услуги (мн. число)'),
        help_text=_('Използва се навсякъде, където сайтът се обръща към "услуги" — напр. страницата за резервация и профила на клиента.'),
    )
    specialist_singular = models.CharField(
        max_length=50, default='специалист', verbose_name=_('Специалист (ед. число)'),
        help_text=_('Използва се навсякъде, където сайтът се обръща към "специалист" — напр. страницата за резервация и профила на клиента.'),
    )
    specialist_plural = models.CharField(
        max_length=50, default='специалисти', verbose_name=_('Специалисти (мн. число)'),
        help_text=_('Използва се навсякъде, където сайтът се обръща към "специалисти" — напр. страницата за резервация и профила на клиента.'),
    )

    booking_enabled = models.BooleanField(
        default=True, verbose_name=_('Резервации активни'),
        help_text=_(
            'Когато е изключено, скрива всички бутони/линкове за резервация по целия сайт '
            '(горно меню, начална страница, страница с услуги, профил на клиента).'
        ),
    )
    comments_enabled = models.BooleanField(
        default=True, verbose_name=_('Коментари активни'),
        help_text=_('Когато е изключено, скрива секцията с отзиви на началната страница.'),
    )
    google_login_enabled = models.BooleanField(
        default=True, verbose_name=_('Вход с Google активен'),
        help_text=_('Когато е изключено, скрива опцията "Вход с Google" в модала за вход.'),
    )

    watermark_placement = models.CharField(
        max_length=10, choices=watermark.PLACEMENT_CHOICES,
        default=watermark.PRESETS[watermark.DEFAULT_PRESET]['placement'],
        verbose_name=_('Воден знак: разположение'),
        help_text=_(
            'Начална стойност за всяка нова галерия за преглед на снимки: къде стои '
            'водният знак върху снимките, които клиентът вижда при прегледа. Може да се '
            'промени за отделна галерия на страницата за качване на снимки.'
        ),
    )
    watermark_density = models.CharField(
        max_length=10, choices=watermark.DENSITY_CHOICES,
        default=watermark.PRESETS[watermark.DEFAULT_PRESET]['density'],
        verbose_name=_('Воден знак: гъстота'),
        help_text=_(
            'Начална стойност за всяка нова галерия за преглед на снимки: колко често се '
            'повтаря водният знак, когато е "По цялата снимка". Може да се промени за '
            'отделна галерия на страницата за качване на снимки.'
        ),
    )
    watermark_text_size = models.CharField(
        max_length=10, choices=watermark.TEXT_SIZE_CHOICES,
        default=watermark.PRESETS[watermark.DEFAULT_PRESET]['text_size'],
        verbose_name=_('Воден знак: размер на текста'),
        help_text=_(
            'Начална стойност за всяка нова галерия за преглед на снимки: колко голям е '
            'текстът на водния знак върху снимките, които клиентът вижда при прегледа. '
            'Може да се промени за отделна галерия на страницата за качване на снимки.'
        ),
    )
    watermark_opacity = models.PositiveSmallIntegerField(
        default=watermark.PRESETS[watermark.DEFAULT_PRESET]['opacity'],
        validators=[
            MinValueValidator(watermark.OPACITY_MIN), MaxValueValidator(watermark.OPACITY_MAX),
        ],
        verbose_name=_('Воден знак: плътност (%)'),
        help_text=_(
            'Начална стойност за всяка нова галерия за преглед на снимки: колко ясно се '
            'вижда водният знак върху снимките при прегледа — от 10 (едва се вижда) до '
            '60 (силно изпъква). Може да се промени за отделна галерия на страницата за '
            'качване на снимки.'
        ),
    )
    watermark_max_size = models.PositiveSmallIntegerField(
        choices=watermark.MAX_SIZE_CHOICES, default=watermark.DEFAULT_MAX_SIZE,
        verbose_name=_('Най-голям размер за клиента'),
        help_text=_(
            'Начална стойност за всяка нова галерия за преглед на снимки: най-голямата '
            'дължина на страната (в пиксели), с която клиентът вижда снимките при '
            'прегледа. Може да се промени за отделна галерия на страницата за качване '
            'на снимки.'
        ),
    )
    watermark_extra_text = models.CharField(
        max_length=watermark.EXTRA_TEXT_MAX_LENGTH, blank=True,
        verbose_name=_('Воден знак: допълнителен текст'),
        help_text=_(
            'Начална стойност за всяка нова галерия за преглед на снимки: кратък текст '
            '(до 40 знака, напр. името на студиото), изписан след името на клиента във '
            'водния знак. Може да се промени за отделна галерия на страницата за '
            'качване на снимки. Ако е празно, се изписва само името на клиента.'
        ),
    )
    block_image_saving = models.BooleanField(
        default=True, verbose_name=_('Блокирай десен бутон и запазване'),
        help_text=_(
            'Когато е включено, клиентът не може да отвори менюто с десен бутон, да '
            'издърпа или да запази с продължително натискане снимките при прегледа на '
            'снимки. Това затруднява копирането, но не може да спре снимка на екрана.'
        ),
    )

    class Meta:
        verbose_name = _('Настройки на сайта')
        verbose_name_plural = _('Настройки на сайта')

    def save(self, *args, **kwargs):
        if not self.pk and SiteConfiguration.objects.exists():
            return
        super().save(*args, **kwargs)

    @classmethod
    def get_solo(cls):
        obj, created = cls.objects.get_or_create(pk=1)
        return obj

    def __str__(self):
        return str(self._meta.verbose_name)

