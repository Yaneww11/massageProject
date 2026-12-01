import hashlib
import logging
import os
import zipfile
from io import BytesIO

from django.conf import settings
from django import forms as django_forms
from django.core.exceptions import ValidationError
from django.shortcuts import render, redirect, get_object_or_404
from django.urls import reverse, reverse_lazy
from django.utils.cache import add_never_cache_headers, patch_vary_headers
from django.views.generic import TemplateView, ListView, CreateView
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.auth.decorators import login_required
from django.core import signing
from django.core.exceptions import PermissionDenied
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.core.paginator import Paginator
from django.http.request import validate_host
from django.utils import timezone
from django.utils.translation import gettext as _, gettext_lazy as _lazy
from datetime import datetime, timedelta
from django.db import IntegrityError, transaction
from django.db.models import Count, Max, Q, Value
from django.db.models.functions import Concat
from django.contrib import messages
from django.core.cache import cache
from django.http import HttpResponse, FileResponse, JsonResponse, Http404
from PIL import Image as PILImage, ImageDraw, ImageFont

from massageProject.main_app.context_processors import get_homepage
from massageProject.main_app.signals import delete_file_from_gcs
from massageProject.main_app.emails import send_gallery_ready_email, send_marks_finalized_email
from massageProject.main_app.ics import build_reservation_ics
from massageProject.main_app.forms import ReservationCreateForm, ReservationEditForm, \
    ReservationDeleteForm, CommentForm, UserNameForm, ProofingGalleryUploadForm, \
    ProofingLabelFormSet, TimeOffForm, WatermarkSettingsForm
from massageProject.main_app.mixins import BookingEnabledMixin, booking_enabled_required, \
    CommentsEnabledMixin, comments_enabled_required, PhotographerModeMixin
from massageProject.main_app.models import Service, Specialist, Reservation, Comment, WorkingHours, ServiceGroup, \
    Gallery, Image, ImageProof, PhotoLabel, SiteConfiguration, TimeOff
from massageProject.main_app import watermark

logger = logging.getLogger(__name__)


@booking_enabled_required
@login_required
def check_availability(request):
    specialist_id = request.GET.get('specialist_id')
    date_str = request.GET.get('date')
    service_id = request.GET.get('service_id')

    if not all([specialist_id, date_str, service_id]):
        return JsonResponse({'error': 'Missing parameters'}, status=400)

    try:
        date_obj = datetime.strptime(date_str, '%Y-%m-%d').date()
        service = Service.objects.get(pk=service_id)
        specialist = Specialist.objects.get(pk=specialist_id)
    except (ValueError, Service.DoesNotExist, Specialist.DoesNotExist):
        return JsonResponse({'error': 'Invalid parameters'}, status=400)

    # 1. Get working hours for the day
    day_of_week = date_obj.weekday()
    working_hours = WorkingHours.objects.filter(specialist=specialist, day_of_week=day_of_week).first()

    if not working_hours:
        return JsonResponse({'slots': []})  # Not working

    # 2. Generate 30-min slots
    slots = []
    current_dt = datetime.combine(date_obj, working_hours.start_time)
    end_dt = datetime.combine(date_obj, working_hours.end_time)
    
    # Lead time check (2 hours)
    min_time = timezone.localtime(timezone.now()) + timedelta(hours=2)

    duration = timedelta(minutes=service.duration_in_minutes)

    # 3. Get existing reservations for overlap check
    existing_reservations = Reservation.objects.select_related('service').filter(
        specialist=specialist,
        date=date_obj,
        status=Reservation.STATUS_ACTIVE
    )

    # 4. Time Off overlapping the day — shown to the client as plain 'taken'
    time_off = list(TimeOff.objects.filter(
        specialist=specialist,
        start__lt=timezone.make_aware(datetime.combine(date_obj + timedelta(days=1), datetime.min.time())),
        end__gt=timezone.make_aware(datetime.combine(date_obj, datetime.min.time())),
    ))

    while current_dt + duration <= end_dt:
        slot_time = current_dt.time()
        slot_end_dt = current_dt + duration
        
        is_available = True
        reason = None

        # Check lead time
        if timezone.make_aware(current_dt) < min_time:
            is_available = False
            reason = 'past'
        else:
            # Check overlap
            for res in existing_reservations:
                res_start = datetime.combine(date_obj, res.time)
                res_end = res_start + timedelta(minutes=res.service.duration_in_minutes)
                
                # Overlap if: (StartA < EndB) and (EndA > StartB)
                if current_dt < res_end and slot_end_dt > res_start:
                    is_available = False
                    reason = 'taken'
                    break

            slot_start_aware = timezone.make_aware(current_dt)
            slot_end_aware = timezone.make_aware(slot_end_dt)
            if is_available and any(t.start < slot_end_aware and t.end > slot_start_aware for t in time_off):
                is_available = False
                reason = 'taken'

        slots.append({
            'time': slot_time.strftime('%H:%M'),
            'available': is_available,
            'reason': reason
        })
        
        current_dt += timedelta(minutes=30)

    return JsonResponse({'slots': slots})


# Create your views here.
class Index(TemplateView):
    template_name = 'pages/home.html'

    def get(self, request, *args, **kwargs):
        context = self.get_context_data(**kwargs)
        context['is_photographer_website'] = settings.IS_PHOTOGRAPHER_WEBSITE
        context['page'] = get_homepage()
        services = list(Service.objects.filter(home_page=True).order_by('-updated_at')[:3])
        context['services'] = services
        context['featured_has_images'] = bool(services) and all(m.image for m in services)
        gallery = context['page'].gallery if context['page'] else None
        context['gallery'] = gallery
        context['gallery_images'] = gallery.images.all()[:3] if gallery else []
        context['comments'] = Comment.objects.filter(is_reviewed=True).order_by('-created_at')[:10]
        return self.render_to_response(context)

class PrivacyPolicyView(TemplateView):
    template_name = 'pages/privacy_policy.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['page'] = get_homepage()
        return context

class ServicesDashboard(ListView):
    model = Service
    template_name = 'pages/services_page.html'
    context_object_name = 'services'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['groups'] = ServiceGroup.objects.filter(services__isnull=False).distinct()
        return context

class ReservationPage(BookingEnabledMixin, LoginRequiredMixin, CreateView):
    model = Reservation
    template_name = 'pages/reservation.html'
    form_class = ReservationCreateForm
    success_url = reverse_lazy('profile_page')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        user = self.request.user
        if not (user.first_name and user.last_name) and 'name_form' not in context:
            context['name_form'] = UserNameForm()
        context['specialists'] = Specialist.objects.all()
        context['services_data'] = [
            {
                'id': m.pk,
                'name': m.name,
                'duration': m.duration_in_minutes,
                'price': str(m.price).rstrip('0').rstrip('.') if m.price else '',
                'desc': m.short_description or (m.description[:100] if m.description else ''),
            }
            for m in Service.objects.all()
        ]
        return context

    def post(self, request, *args, **kwargs):
        self.object = None
        user = request.user
        name_form = None
        name_valid = True

        if not (user.first_name and user.last_name):
            name_form = UserNameForm(request.POST)
            if name_form.is_valid():
                user.first_name = name_form.cleaned_data['first_name']
                user.last_name = name_form.cleaned_data['last_name']
                user.save(update_fields=['first_name', 'last_name'])
                name_form = None
            else:
                name_valid = False

        form = self.get_form()

        if form.is_valid() and name_valid:
            return self.form_valid(form)

        if self.request.headers.get('X-Requested-With') == 'XMLHttpRequest':
            all_errors = {}
            for f, e in form.errors.items():
                all_errors[f] = list(e)
            if name_form is not None:
                for f, e in name_form.errors.items():
                    all_errors[f] = list(e)
            return JsonResponse({'success': False, 'errors': all_errors}, status=400)

        extra = {'form': form}
        if name_form is not None:
            extra['name_form'] = name_form
        return self.render_to_response(self.get_context_data(**extra))

    def form_valid(self, form):
        form.instance.user = self.request.user
        self.object = form.save()
        if self.request.headers.get('X-Requested-With') == 'XMLHttpRequest':
            r = self.object
            price = r.service.price
            price_str = str(price).rstrip('0').rstrip('.') if price else ''
            return JsonResponse({
                'success': True,
                'booking': {
                    'service': r.service.name,
                    'duration': f"{r.service.duration_in_minutes} мин",
                    'price': f"{price_str} €" if price_str else '',
                    'specialist': r.specialist.name,
                    'date': r.date.strftime('%d.%m.%Y'),
                    'time': r.time.strftime('%H:%M'),
                },
                'contact': str(self.request.user.email or self.request.user.phone_number),
            })
        return redirect(self.get_success_url())

    def get_initial(self):
        initial = super().get_initial()
        if 'pk' in self.kwargs:
            initial['service'] = self.kwargs['pk']
        elif self.request.GET.get('service'):
            initial['service'] = self.request.GET.get('service')
        return initial

class AboutPage(TemplateView):
    template_name = 'pages/about.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['comments'] = Comment.objects.filter(is_reviewed=True).order_by('-created_at')[:15]
        context['total_comments_count'] = Comment.objects.filter(is_reviewed=True).count()
        if 'form' not in context:
            context['form'] = CommentForm()

        user = self.request.user
        if user.is_authenticated and not (user.first_name and user.last_name) and 'name_form' not in context:
            context['name_form'] = UserNameForm()
        return context

    def post(self, request, *args, **kwargs):
        from massageProject.main_app.models import SiteConfiguration
        if not SiteConfiguration.get_solo().comments_enabled:
            raise Http404
        user = request.user
        name_form = None
        name_valid = True

        if user.is_authenticated and not (user.first_name and user.last_name):
            name_form = UserNameForm(request.POST)
            if name_form.is_valid():
                user.first_name = name_form.cleaned_data['first_name']
                user.last_name = name_form.cleaned_data['last_name']
                user.save(update_fields=['first_name', 'last_name'])
                name_form = None
            else:
                name_valid = False

        form = CommentForm(request.POST)

        if form.is_valid() and name_valid:
            comment = form.save(commit=False)
            if user.is_authenticated:
                comment.user = user
                comment.author = user.get_full_name()
            comment.save()
            messages.success(request, _('Вашият коментар е изпратен успешно и ще бъде публикуван след преглед.'))
            return redirect('about_page')

        extra = {'form': form}
        if name_form:
            extra['name_form'] = name_form

        return self.render_to_response(self.get_context_data(**extra))

from django.views.decorators.http import require_POST

@comments_enabled_required
@login_required
@require_POST
def submit_comment(request):
    # Rate limit: 1 comment per 60 seconds per IP
    ip = request.META.get('HTTP_X_FORWARDED_FOR', request.META.get('REMOTE_ADDR', ''))
    ip = ip.split(',')[0].strip()
    cache_key = f'comment_rl_{ip}'
    if cache.get(cache_key):
        return JsonResponse({'success': False, 'error': _('Моля, изчакайте преди да изпратите нов коментар.')}, status=429)
    cache.set(cache_key, 1, timeout=60)

    content = request.POST.get('content', '').strip()
    try:
        rating = max(1, min(5, int(request.POST.get('rating', 5))))
    except (ValueError, TypeError):
        rating = 5

    if not content:
        return JsonResponse({'success': False, 'error': _('Въведете мнение')}, status=400)

    if len(content) > 2000:
        return JsonResponse({'success': False, 'error': _('Мнението не може да надвишава 2000 символа.')}, status=400)

    user = request.user
    if not (user.first_name and user.last_name):
        return JsonResponse({'success': False, 'error': _('Моля, въведете име и фамилия чрез формата за мнение на страница „За нас“, преди да публикувате мнение.')}, status=400)

    comment = Comment(content=content, rating=rating, is_reviewed=False)
    comment.user = user
    comment.author = user.get_full_name()
    reservation_id = request.POST.get('reservation_id')
    if reservation_id:
        try:
            comment.reservation = Reservation.all_objects.get(pk=reservation_id, user=user)
        except (Reservation.DoesNotExist, ValueError):
            pass

    comment.save()
    return JsonResponse({'success': True})


class AllCommentsView(CommentsEnabledMixin, ListView):
    model = Comment
    template_name = 'pages/all_comments.html'
    context_object_name = 'comments'
    paginate_by = 15

    def get_queryset(self):
        return Comment.objects.filter(is_reviewed=True).order_by('-created_at')


def _resolve_photo_workflow_scope(user):
    """(is_staff_mode, specialist) for the photographer-mode photo-workflow
    views — staff full-access takes precedence, mirroring ProfilePage's role
    resolution. Returns (None, None) if the user has neither."""
    if user.has_perm('main_app.view_all_reservations'):
        return True, None
    specialist_link = getattr(user, 'specialist_profile', None)
    if specialist_link and user.has_perm('main_app.view_specialist_reservations'):
        return False, specialist_link
    return None, None


def _next_image_order(gallery):
    highest = gallery.images.aggregate(Max('order'))['order__max']
    return 0 if highest is None else highest + 1


def _already_uploaded(gallery):
    """The (filename, size) pairs a draft already holds. Read once per chunk so
    a resumed upload can skip a file before opening it — skipping after
    conversion would cost the full ~1s per already-uploaded frame."""
    return set(gallery.images.values_list('source_name', 'source_size'))


def _save_uploaded_images(request, gallery, uploaded_files, on_error=None):
    """Convert and store each uploaded file, appending to whatever the gallery
    already holds. Files already present under the same (name, size) are
    skipped so an interrupted upload can be resumed by reselecting the folder.

    Per-file failures are reported and skipped rather than failing the batch.
    Returns (saved, skipped).
    """
    image_validator = django_forms.ImageField()
    seen = _already_uploaded(gallery)
    order = _next_image_order(gallery)
    saved = skipped = 0
    for uploaded_file in uploaded_files:
        # Read before save(): WebP conversion rewrites both name and size.
        source_name, source_size = uploaded_file.name, uploaded_file.size
        if (source_name, source_size) in seen:
            skipped += 1
            continue
        try:
            image_validator.clean(uploaded_file)
            image = Image(
                gallery=gallery, image=uploaded_file, order=order,
                source_name=source_name, source_size=source_size,
            )
            image.full_clean()
            image.save()
        except ValidationError as exc:
            message = _('Пропусната %(name)s: %(error)s') % {
                'name': source_name, 'error': '; '.join(exc.messages),
            }
            if on_error is not None:
                on_error(message)
            else:
                messages.error(request, message)
            continue
        seen.add((source_name, source_size))
        order += 1
        saved += 1
    return saved, skipped


class GalleryUploadBaseView(PhotographerModeMixin, LoginRequiredMixin, TemplateView):
    """Shared plumbing for the photographer's two gallery upload workflows.

    Proofing and final uploads differ only in which gallery type they create,
    which reservations are eligible, whether photo labels are collected, and
    which client email goes out.
    """
    gallery_type = None
    form_class = None
    reservation_field = None
    page_title = None
    uses_labels = False
    uses_watermark_settings = False

    def _load_scope(self):
        is_staff_mode, specialist = _resolve_photo_workflow_scope(self.request.user)
        if is_staff_mode is None:
            raise PermissionDenied
        self.is_staff_mode = is_staff_mode
        self.specialist = specialist

    def _eligible_reservations(self):
        raise NotImplementedError

    def _reservation_queryset(self):
        qs = self._eligible_reservations().select_related('specialist', 'service', 'user')
        if not self.is_staff_mode:
            qs = qs.filter(specialist=self.specialist)
        return qs.order_by('-date', '-time')

    def _send_client_email(self, reservation):
        raise NotImplementedError

    def _success_message(self, count):
        raise NotImplementedError

    def _email_failed_message(self, count):
        raise NotImplementedError

    def _drafts(self):
        """Unpublished drafts this photographer may resume. Scoped through the
        same reservation queryset the form uses, so ownership is resolved in
        exactly one place."""
        return (
            Gallery.objects
            .filter(
                gallery_type=self.gallery_type,
                published_at__isnull=True,
                draft_reservation__in=self._draftable_reservations(),
            )
            .select_related('draft_reservation__specialist', 'draft_reservation__user')
            .annotate(image_count=Count('images'))
            .order_by('-pk')
        )

    def _draftable_reservations(self):
        """Reservations whose draft this user may touch. Unlike
        _reservation_queryset() this does not exclude reservations that already
        have a draft in progress — that is precisely what resume needs."""
        qs = Reservation.objects.all()
        if not self.is_staff_mode:
            qs = qs.filter(specialist=self.specialist)
        return qs

    def _get_draft(self, gallery_id, allow_published=False):
        try:
            gallery_id = int(gallery_id)
        except (TypeError, ValueError):
            return None
        qs = Gallery.objects.filter(
            pk=gallery_id, gallery_type=self.gallery_type,
            draft_reservation__in=self._draftable_reservations(),
        )
        if not allow_published:
            qs = qs.filter(published_at__isnull=True)
        return qs.first()

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['title'] = self.page_title
        context['drafts'] = self._drafts()
        context['chunk_size'] = settings.GALLERY_UPLOAD_CHUNK_SIZE
        context['upload_text'] = {
            'creating': _('Подготвя се…'),
            'progress': _('Качени {done} от {total}'),
            'publishing': _('Публикува се…'),
            'halted': _('Качването спря: качени {done} от {total}. Можете да продължите по-късно.'),
            'capExceeded': _('Галерията може да съдържа най-много {cap} снимки.'),
            'networkError': _('Няма връзка със сървъра.'),
            'genericError': _('Възникна грешка. Опитайте отново.'),
            'publishUnknown': _(
                'Връзката прекъсна при публикуването. Проверете в профила си дали '
                'галерията е доставена, преди да опитате отново.'
            ),
            'discardConfirm': _('Да бъде ли изтрита тази чернова заедно с качените в нея снимки?'),
        }
        if 'upload_form' not in context:
            initial = {}
            reservation_id = self.request.GET.get('reservation_id')
            if reservation_id:
                initial['reservation'] = reservation_id
            context['upload_form'] = self.form_class(
                reservation_queryset=self._reservation_queryset(), initial=initial,
            )
        if self.uses_labels and 'label_formset' not in context:
            context['label_formset'] = ProofingLabelFormSet(prefix='labels')
        if self.uses_watermark_settings:
            context.update(self._watermark_context(context))
        return context

    def _watermark_context(self, context):
        """The Watermark Settings step: the form, whether it is read-only, and
        what the browser preview needs to redraw for any session chosen."""
        drafts = {
            str(draft.draft_reservation_id): {
                'settings': watermark.settings_of(draft), 'locked': draft.image_count > 0,
            }
            for draft in context['drafts']
        }
        upload_form = context['upload_form']
        reservation_id = str(upload_form['reservation'].value() or '')
        draft = drafts.get(reservation_id)
        locked = bool(draft and draft['locked'])
        watermark_form = context.get('watermark_form')
        if watermark_form is None or locked:
            initial = draft['settings'] if draft else self._initial_watermark_settings()
            watermark_form = WatermarkSettingsForm(initial=initial)
        if locked:
            watermark_form.lock()

        values = {field: watermark_form[field].value() for field in watermark.SETTING_FIELDS}
        try:
            opacity = int(values['watermark_opacity'])
        except (TypeError, ValueError):
            opacity = None
        preset = watermark.matching_preset(
            values['watermark_placement'], values['watermark_density'],
            values['watermark_text_size'], opacity,
        )
        clients = {
            str(r.pk): r.user.get_full_name() or r.user.phone_number or r.user.email
            for r in upload_form.fields['reservation'].queryset
        }
        return {
            'watermark_form': watermark_form,
            'watermark_locked': locked,
            'watermark_preset': preset,
            'watermark_data': {
                'presets': watermark.PRESETS,
                'textSizeScale': watermark.TEXT_SIZE_SCALE,
                'densitySpacing': {key: list(gaps) for key, gaps in watermark.DENSITY_SPACING.items()},
                'defaults': self._initial_watermark_settings(),
                'drafts': drafts,
                'clients': clients,
            },
        }

    def get(self, request, *args, **kwargs):
        self._load_scope()
        return super().get(request, *args, **kwargs)

    def _invalid(self, upload_form, label_formset, watermark_form=None):
        extra = {'label_formset': label_formset} if self.uses_labels else {}
        if watermark_form is not None:
            extra['watermark_form'] = watermark_form
        return self.render_to_response(self.get_context_data(upload_form=upload_form, **extra))

    # ── Chunked upload: create -> chunk* -> publish ──────────────────
    #
    # A 24MP frame costs ~1s of single-threaded CPU to convert, so a request
    # carrying a whole gallery cannot fit in the gunicorn timeout. The browser
    # posts a few images at a time against a draft that only becomes visible
    # to the client at the publish step.

    def post(self, request, *args, **kwargs):
        self._load_scope()
        step = request.POST.get('step')
        if step == 'create':
            return self._step_create(request)
        if step == 'chunk':
            return self._step_chunk(request)
        if step == 'publish':
            return self._step_publish(request)
        if step == 'discard':
            return self._step_discard(request)
        return self._single_shot(request)

    def _error(self, message, status=400):
        return JsonResponse({'success': False, 'error': message}, status=status)

    def _create_draft(self, request):
        """Returns (gallery, error_response). Reuses an existing unpublished
        draft for the same reservation so a resumed upload continues it."""
        upload_form = self.form_class(
            request.POST, reservation_queryset=self._reservation_queryset(),
        )
        upload_form.fields['images'].required = False
        label_formset = ProofingLabelFormSet(request.POST, prefix='labels') if self.uses_labels else None
        if not upload_form.is_valid() or (self.uses_labels and not label_formset.is_valid()):
            return None, self._error(_('Изберете валидна резервация.'))

        reservation = upload_form.cleaned_data['reservation']
        gallery = self._draft_for(reservation)
        settings_form = self._submitted_watermark_settings(request, gallery)
        if settings_form is not None and not settings_form.is_valid():
            return None, self._error(_('Невалидни настройки на водния знак.'))
        if settings_form is not None and gallery is not None:
            for field, value in settings_form.cleaned_data.items():
                setattr(gallery, field, value)
            gallery.save(update_fields=list(settings_form.cleaned_data))
        if gallery is None:
            gallery = Gallery.objects.create(
                gallery_type=self.gallery_type, draft_reservation=reservation,
                **(settings_form.cleaned_data if settings_form is not None else {}),
            )
            if self.uses_labels:
                _create_photo_labels(gallery, label_formset)
        elif self.uses_labels and not gallery.images.exists():
            # Resuming a draft that never got a photo: the photographer may
            # have come back to correct the labels, so honour what they just
            # submitted. Once photos exist the labels are already attached to
            # the client's marks and are left alone.
            gallery.photo_labels.all().delete()
            _create_photo_labels(gallery, label_formset)
        return gallery, None

    def _draft_for(self, reservation):
        return Gallery.objects.filter(
            gallery_type=self.gallery_type, draft_reservation=reservation,
            published_at__isnull=True,
        ).first()

    def _submitted_watermark_settings(self, request, gallery):
        """The bound Watermark Settings form for a create, or None when the
        settings are not taken from the page: a final upload, or a draft whose
        Images were already watermarked with its stored settings. A field the
        request leaves out keeps the draft's value, or the studio default for
        a new draft."""
        if not self.uses_watermark_settings:
            return None
        if gallery is not None and gallery.images.exists():
            return None
        base = watermark.settings_of(gallery) if gallery else self._initial_watermark_settings()
        base.update({field: request.POST[field] for field in watermark.SETTING_FIELDS if field in request.POST})
        return WatermarkSettingsForm(base)

    def _initial_watermark_settings(self):
        """A proofing draft starts from the studio's defaults as they are now;
        later changes to the defaults never reach it."""
        if self.gallery_type != Gallery.TYPE_PROOFING:
            return {}
        return watermark.settings_of(SiteConfiguration.get_solo())

    def _step_create(self, request):
        gallery, error = self._create_draft(request)
        if error:
            return error
        return JsonResponse({
            'success': True,
            'gallery_id': gallery.pk,
            'chunk_size': settings.GALLERY_UPLOAD_CHUNK_SIZE,
            'cap': gallery.image_cap,
            'uploaded': [
                {'name': name, 'size': size}
                for name, size in gallery.images.values_list('source_name', 'source_size')
            ],
        })

    def _check_chunk(self, gallery, uploaded_files):
        """The reason a chunk cannot be accepted, or None."""
        chunk_size = settings.GALLERY_UPLOAD_CHUNK_SIZE
        if len(uploaded_files) > chunk_size:
            return _('Наведнъж може да се качват най-много %(count)d снимки.') % {
                'count': chunk_size,
            }

        # Checked once per chunk against the gallery's current count, not per
        # image: a per-image check is an extra COUNT each time and would trip
        # mid-batch, leaving the gallery partly filled. Files the gallery
        # already holds do not count — a resumed chunk near the cap re-sends
        # them, and they are about to be skipped rather than stored.
        cap = gallery.image_cap
        seen = _already_uploaded(gallery)
        incoming = sum(
            1 for f in uploaded_files if (f.name, f.size) not in seen
        )
        if gallery.images.count() + incoming > cap:
            return _('Галерията може да съдържа най-много %(cap)d снимки.') % {'cap': cap}
        return None

    def _append_chunk(self, request, gallery, uploaded_files):
        """Returns (saved, skipped, errors, refusal_message)."""
        refusal = self._check_chunk(gallery, uploaded_files)
        if refusal:
            return 0, 0, [], refusal

        errors = []
        saved, skipped = _save_uploaded_images(
            request, gallery, uploaded_files, on_error=errors.append,
        )
        return saved, skipped, errors, None

    def _step_chunk(self, request):
        gallery = self._get_draft(request.POST.get('gallery_id'))
        if gallery is None:
            return self._error(_('Черновата не е намерена.'))

        saved, skipped, errors, refusal = self._append_chunk(
            request, gallery, request.FILES.getlist('images'),
        )
        if refusal:
            return self._error(refusal)
        return JsonResponse({
            'success': True, 'saved': saved, 'skipped': skipped,
            'total': gallery.images.count(), 'errors': errors,
        })

    def _publish_draft(self, request, gallery):
        """Returns (error_message, email_sent). Attaching the gallery to the
        reservation and sending the client email happen only here."""
        if gallery.is_published:
            return None, True  # already published; never send a second email
        if not gallery.images.exists():
            return _('Черновата няма качени снимки.'), False

        reservation = gallery.draft_reservation
        setattr(reservation, self.reservation_field, gallery)
        update_fields = [self.reservation_field]
        if self.uses_labels:
            reservation.need_client_review = True
            update_fields.append('need_client_review')
        try:
            reservation.save(update_fields=update_fields)
        except (ValidationError, IntegrityError) as exc:
            detail = '; '.join(exc.messages) if isinstance(exc, ValidationError) else str(exc)
            return _('Резервацията не можа да бъде обновена: %(error)s') % {'error': detail}, False

        gallery.published_at = timezone.now()
        gallery.save(update_fields=['published_at'])
        return None, self._send_client_email(reservation)

    def _step_publish(self, request):
        gallery = self._get_draft(request.POST.get('gallery_id'), allow_published=True)
        if gallery is None:
            return self._error(_('Черновата не е намерена.'))
        error, email_sent = self._publish_draft(request, gallery)
        if error:
            return self._error(error)
        count = gallery.images.count()
        return JsonResponse({
            'success': True, 'total': count, 'email_sent': email_sent,
            'message': str(self._success_message(count) if email_sent
                           else self._email_failed_message(count)),
        })

    def _step_discard(self, request):
        gallery = self._get_draft(request.POST.get('gallery_id'))
        if gallery is None:
            return self._error(_('Черновата не е намерена.'))
        gallery.delete()
        return JsonResponse({'success': True})

    def _single_shot(self, request):
        """Plain (non-JS) form submit: the same create -> chunk -> publish path
        in one request. Fine for a handful of images; a large gallery needs the
        browser to drive the steps."""
        # Validate before creating anything: a rejected submit must not leave
        # an empty draft sitting in the photographer's resume list.
        upload_form = self.form_class(
            request.POST, request.FILES, reservation_queryset=self._reservation_queryset(),
        )
        label_formset = ProofingLabelFormSet(request.POST, prefix='labels') if self.uses_labels else None
        if not upload_form.is_valid() or (self.uses_labels and not label_formset.is_valid()):
            return self._invalid(upload_form, label_formset)
        settings_form = self._submitted_watermark_settings(
            request, self._draft_for(upload_form.cleaned_data['reservation']),
        )
        if settings_form is not None and not settings_form.is_valid():
            return self._invalid(upload_form, label_formset, settings_form)

        gallery, error = self._create_draft(request)
        if error:
            return self._invalid(upload_form, label_formset, settings_form)
        # _create_draft may have handed back a draft built up by earlier
        # chunked sessions, which must survive anything that goes wrong here.
        had_earlier_work = gallery.images.exists()

        def abandon():
            if not had_earlier_work:
                gallery.delete()
            return self._invalid(upload_form, label_formset)

        saved, _skipped, errors, refusal = self._append_chunk(
            request, gallery, upload_form.cleaned_data['images'],
        )
        for message in errors:
            messages.error(request, message)
        if refusal is not None:
            messages.error(request, refusal)
            return abandon()

        if not gallery.images.exists():
            messages.error(request, _('Нито една снимка не беше качена успешно.'))
            return abandon()

        publish_error, email_sent = self._publish_draft(request, gallery)
        if publish_error:
            messages.error(request, publish_error)
            return abandon()

        count = gallery.images.count()
        if email_sent:
            messages.success(request, self._success_message(count))
        else:
            messages.warning(request, self._email_failed_message(count))
        return redirect('profile_page')


def _create_photo_labels(gallery, label_formset):
    order = 0
    for label_form in label_formset:
        if not label_form.cleaned_data:
            continue
        name = label_form.cleaned_data.get('name')
        if name:
            PhotoLabel.objects.create(gallery=gallery, name=name, order=order)
            order += 1


class ProofingGalleryUploadView(GalleryUploadBaseView):
    template_name = 'pages/proofing_gallery_upload.html'
    gallery_type = Gallery.TYPE_PROOFING
    form_class = ProofingGalleryUploadForm
    reservation_field = 'gallery'
    page_title = _lazy('Качване на галерия за преглед')
    uses_labels = True
    uses_watermark_settings = True

    def _eligible_reservations(self):
        return Reservation.objects.filter(gallery__isnull=True, date__lte=timezone.localdate())

    def _send_client_email(self, reservation):
        return send_gallery_ready_email(reservation)

    def _success_message(self, count):
        return _('Галерията е качена успешно (%(count)d снимки).') % {'count': count}

    def _email_failed_message(self, count):
        return _(
            'Галерията е качена успешно (%(count)d снимки), но имейлът до клиента не бе изпратен.'
        ) % {'count': count}



@login_required
@require_POST
def mark_finals_delivered(request, reservation_id):
    """Stamp finals as delivered by hand (photos handed over in person). Sends no email."""
    if not settings.IS_PHOTOGRAPHER_WEBSITE:
        raise Http404
    reservation = _get_owned_reservation_for_photo_workflow(request, reservation_id)
    if reservation.finals_delivered_at:
        messages.info(request, _('Финалните снимки вече са отбелязани като предадени.'))
    else:
        reservation.finals_delivered_at = timezone.now()
        try:
            reservation.save()
        except ValidationError as exc:
            messages.error(request, ' '.join(exc.messages))
        else:
            messages.success(request, _('Финалните снимки са отбелязани като предадени.'))
    return _redirect_to_profile_table(request)


# One plain request, no chunking: kept small so the WebP conversion of the
# whole batch stays inside the gunicorn timeout (see GALLERY_UPLOAD_CHUNK_SIZE).
# If production starts timing out, lower this rather than adding chunking.
ADD_PROOFING_IMAGES_MAX = 10


@login_required
@require_POST
def add_proofing_images(request, reservation_id):
    """Append up to ADD_PROOFING_IMAGES_MAX images to the Proofing Gallery of a
    reservation awaiting client review. All-or-nothing, and sends no email."""
    if not settings.IS_PHOTOGRAPHER_WEBSITE:
        raise Http404
    reservation = _get_owned_reservation_for_photo_workflow(request, reservation_id)
    uploaded_files = request.FILES.getlist('images')
    error = None
    if reservation.phase != Reservation.PHASE_AWAITING_REVIEW:
        error = _('Снимки могат да се добавят само докато резервацията изчаква преглед от клиента.')
    elif not uploaded_files:
        error = _('Изберете поне една снимка.')
    elif len(uploaded_files) > ADD_PROOFING_IMAGES_MAX:
        error = _('Наведнъж може да се добавят най-много %(count)d снимки.') % {
            'count': ADD_PROOFING_IMAGES_MAX,
        }
    elif reservation.gallery.images.count() + len(uploaded_files) > reservation.gallery.image_cap:
        error = _('Галерията може да съдържа най-много %(cap)d снимки.') % {
            'cap': reservation.gallery.image_cap,
        }

    images = []
    if error is None:
        # Validate every file before storing any, so a rejected batch leaves
        # the client's gallery exactly as it was.
        image_validator = django_forms.ImageField()
        order = _next_image_order(reservation.gallery)
        errors = []
        for offset, uploaded_file in enumerate(uploaded_files):
            image = Image(
                gallery=reservation.gallery, image=uploaded_file, order=order + offset,
                source_name=uploaded_file.name, source_size=uploaded_file.size,
            )
            try:
                image_validator.clean(uploaded_file)
                image.full_clean()
            except ValidationError as exc:
                errors.append(_('%(name)s: %(error)s') % {
                    'name': uploaded_file.name, 'error': '; '.join(exc.messages),
                })
            images.append(image)
        if errors:
            error = _('Нито една снимка не беше добавена. %(errors)s') % {'errors': ' '.join(errors)}

    if error is None:
        try:
            with transaction.atomic():
                for image in images:
                    image.save()
        except Exception:
            # Validation only reads headers; the WebP conversion in save() is
            # the first full decode, and storage can fail too. The rows roll
            # back but stored files don't, so remove whatever was written.
            logger.exception('Adding images to the gallery of reservation %s failed', reservation.pk)
            for image in images:
                if image.image and image.image._committed:
                    delete_file_from_gcs(image.image.name)
            error = _('Нито една снимка не беше добавена. Възникна грешка при обработката на снимките.')

    if error is None:
        messages.success(request, _('Добавени снимки: %(count)d.') % {'count': len(images)})
    else:
        messages.error(request, error)
    return _redirect_to_profile_table(request)


def _redirect_to_profile_table(request):
    # Only a querystring is carried back, never a URL, so this can't redirect off-site.
    query = request.POST.get('return_query', '')
    target = reverse('profile_page')
    if query and not query.startswith(('/', '\\')) and '//' not in query:
        target += '?' + query
    return redirect(target)


def _get_owned_reservation_for_photo_workflow(request, reservation_id):
    """Ownership + role check shared by the Marked Photos view and its
    downloads: the owning specialist, or staff on behalf of any specialist."""
    reservation = get_object_or_404(Reservation, pk=reservation_id)
    is_staff_mode, specialist = _resolve_photo_workflow_scope(request.user)
    if is_staff_mode is None:
        raise PermissionDenied
    if not is_staff_mode and reservation.specialist_id != specialist.pk:
        raise PermissionDenied
    return reservation


def _marked_images_queryset(reservation):
    if not reservation.gallery_id:
        return Image.objects.none()
    return (
        Image.objects.filter(gallery=reservation.gallery, proof__is_marked=True)
        .select_related('proof').prefetch_related('proof__labels').order_by('order')
    )


class MarkedPhotosView(PhotographerModeMixin, LoginRequiredMixin, TemplateView):
    template_name = 'pages/marked_photos.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        reservation = _get_owned_reservation_for_photo_workflow(self.request, self.kwargs['reservation_id'])
        context['title'] = _('Маркирани снимки')
        context['reservation'] = reservation
        context['marked_images'] = list(_marked_images_queryset(reservation))
        return context


@login_required
def serve_marked_photo_image(request, reservation_id, image_id):
    if not settings.IS_PHOTOGRAPHER_WEBSITE:
        raise Http404
    reservation = _get_owned_reservation_for_photo_workflow(request, reservation_id)
    image = get_object_or_404(_marked_images_queryset(reservation), pk=image_id)
    return FileResponse(image.image.open('rb'))


@login_required
def download_marked_photo(request, reservation_id, image_id):
    if not settings.IS_PHOTOGRAPHER_WEBSITE:
        raise Http404
    reservation = _get_owned_reservation_for_photo_workflow(request, reservation_id)
    image = get_object_or_404(_marked_images_queryset(reservation), pk=image_id)
    return FileResponse(image.image.open('rb'), as_attachment=True, filename=image.download_name)


def _zip_images_response(images, filename):
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_STORED) as archive:
        used_names = set()
        for image in images:
            name = image.download_name
            stem, ext = os.path.splitext(name)
            suffix = 2
            while name in used_names:
                name = f'{stem}-{suffix}{ext}'
                suffix += 1
            used_names.add(name)
            with image.image.open('rb') as source:
                archive.writestr(name, source.read())
    buffer.seek(0)

    response = HttpResponse(buffer.getvalue(), content_type='application/zip')
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    return response


@login_required
def download_marked_photos_zip(request, reservation_id):
    if not settings.IS_PHOTOGRAPHER_WEBSITE:
        raise Http404
    reservation = _get_owned_reservation_for_photo_workflow(request, reservation_id)
    images = _marked_images_queryset(reservation)
    return _zip_images_response(images, f'marked-photos-reservation-{reservation.pk}.zip')


class ProfilePage(LoginRequiredMixin, TemplateView):
    template_name = 'pages/my_profile.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        user = self.request.user
        context['is_photographer_website'] = settings.IS_PHOTOGRAPHER_WEBSITE

        specialist_link = getattr(user, 'specialist_profile', None)

        if user.has_perm('main_app.view_all_reservations'):
            context['role'] = 'staff'
            context['title'] = _('Управление на резервации')
            context['specialists'] = list(Specialist.objects.order_by('name'))
            base_qs = Reservation.objects.all()
            context.update(_build_reservations_table_context(self.request, base_qs, is_staff=True))
            context.update(_build_time_off_context(None, kwargs.get('time_off_form')))
        elif specialist_link and user.has_perm('main_app.view_specialist_reservations'):
            context['role'] = 'specialist'
            # _("график") is nested in an f-string; makemessages can't extract it — the .po/.mo entries for it are maintained by hand.
            context['title'] = f'{user.get_full_name()} - {_("график")}'
            base_qs = Reservation.objects.filter(specialist=specialist_link)
            context.update(_build_reservations_table_context(self.request, base_qs, is_staff=False))
            context.update(_build_time_off_context(specialist_link, kwargs.get('time_off_form')))
        else:
            context['role'] = 'client'
            user_qs = Reservation.objects.filter(user=user)
            active_reservations = list(user_qs.active().order_by('date', 'time'))
            past_reservations = list(user_qs.past().order_by('-date', '-time')[:5])
            context['title'] = f'{user.get_full_name()} - {_("резервации")}'

            context['active_reservations'] = active_reservations
            context['past_reservations'] = past_reservations
            context['next_reservation'] = active_reservations[0] if active_reservations else None
            context['today'] = timezone.localdate()

            context['has_photos_to_review'] = (
                settings.IS_PHOTOGRAPHER_WEBSITE
                and _get_reviewable_proofing_reservation(user) is not None
            )

            # Metrics
            context['total_visits'] = Reservation.all_objects.filter(user=user, status='completed').count()
            context['upcoming_count'] = len(active_reservations)
            fav = (Reservation.objects.filter(user=user)
                   .values('service__name').annotate(c=Count('id')).order_by('-c').first())
            context['favorite_service'] = fav['service__name'] if fav else None
            context['client_since'] = user.date_joined.year

            # Studio info and working hours -- business_info is already supplied
            # globally by the admin_branding context processor, no need to
            # re-fetch it here.
            homepage = get_homepage()
            context['working_hours'] = list(homepage.business_working_hours.order_by('order')) if homepage else []

            # Map of reviewed past reservations {reservation_id: comment}
            reviewed = Comment.objects.filter(reservation__in=past_reservations).select_related('reservation')
            context['reviewed_map'] = {c.reservation_id: c for c in reviewed}

        return context

    def render_to_response(self, context, **response_kwargs):
        # The table's pager and filters fetch just the table, to swap it in place.
        if (self.request.headers.get('X-Requested-With') == 'XMLHttpRequest'
                and context['role'] in ('staff', 'specialist')):
            response = self.response_class(
                request=self.request, template=['partials/specialist_reservations_table.html'],
                context=context, using=self.template_engine, **response_kwargs,
            )
            add_never_cache_headers(response)
        else:
            response = super().render_to_response(context, **response_kwargs)
        patch_vary_headers(response, ['X-Requested-With'])
        return response


RESERVATIONS_TABLE_PAGE_SIZE = 15
# Photographer-site phase filter value that shows every row, including the
# finals-delivered and no-show ones the default hides.
PHASE_FILTER_ALL = 'all'


def _build_reservations_table_context(request, base_qs, is_staff):
    """Filterable/sortable reservations table shared by the specialist and
    staff branches of the profile page. Default sort is soonest-upcoming
    first: reservations still to come, soonest first, then past ones, most
    recent first — mirroring the client profile's active/past convention."""
    is_photographer = settings.IS_PHOTOGRAPHER_WEBSITE

    qs = base_qs.select_related('service', 'specialist', 'user')

    phase_choices = list(Reservation.PHOTO_PHASE_CHOICES) if is_photographer else []
    phase_choices += [c for c in Reservation.STATUS_CHOICES if c[0] != Reservation.STATUS_DELETED]

    selected_phase = request.GET.get('phase', '')
    if selected_phase == PHASE_FILTER_ALL and not is_photographer:
        selected_phase = ''
    if selected_phase and selected_phase != PHASE_FILTER_ALL:
        phase_q = Reservation.phase_query(selected_phase)
        if phase_q is not None:
            qs = qs.filter(phase_q)
        else:
            selected_phase = ''
    if is_photographer and not selected_phase:
        qs = qs.exclude(Reservation.phase_query(Reservation.PHASE_FINALS_DELIVERED))
        qs = qs.exclude(Reservation.phase_query(Reservation.STATUS_NOSHOW))

    date_from = request.GET.get('date_from', '')
    if date_from:
        try:
            qs = qs.filter(date__gte=datetime.strptime(date_from, '%Y-%m-%d').date())
        except ValueError:
            date_from = ''

    date_to = request.GET.get('date_to', '')
    if date_to:
        try:
            qs = qs.filter(date__lte=datetime.strptime(date_to, '%Y-%m-%d').date())
        except ValueError:
            date_to = ''

    service_id = request.GET.get('service_id', '')
    if service_id:
        if service_id.isdigit():
            qs = qs.filter(service_id=service_id)
        else:
            service_id = ''

    specialist_id = ''
    if is_staff:
        specialist_id = request.GET.get('specialist_id', '')
        if specialist_id:
            if specialist_id.isdigit():
                qs = qs.filter(specialist_id=specialist_id)
            else:
                specialist_id = ''

    query = request.GET.get('q', '').strip()
    if ' ' in query:
        qs = qs.annotate(
            client_full_name=Concat('user__first_name', Value(' '), 'user__last_name')
        ).filter(client_full_name__icontains=query)
    elif query:
        qs = qs.filter(
            Q(user__first_name__icontains=query) | Q(user__last_name__icontains=query) |
            Q(user__phone_number__icontains=query)
        )

    now = timezone.localtime()
    today, current_time = now.date(), now.time()
    upcoming_q = Q(date__gt=today) | Q(date=today, time__gte=current_time)
    upcoming = list(qs.filter(upcoming_q).order_by('date', 'time'))
    past = list(qs.exclude(upcoming_q).order_by('-date', '-time'))
    page_obj = Paginator(upcoming + past, RESERVATIONS_TABLE_PAGE_SIZE).get_page(request.GET.get('page'))

    # Querystring of the current filters, for the pager links to carry along.
    filter_params = request.GET.copy()
    filter_params.pop('page', None)

    return {
        'reservations': page_obj.object_list,
        'page_obj': page_obj,
        'filter_query': filter_params.urlencode(),
        'phase_choices': phase_choices,
        'selected_phase': selected_phase,
        'date_from': date_from,
        'date_to': date_to,
        'services': list(Service.objects.order_by('name')),
        'service_id': service_id,
        'specialist_id': specialist_id,
        'query': query,
        'add_images_max': ADD_PROOFING_IMAGES_MAX,
    }


def _time_off_scope(user):
    """The Specialist whose Time Off `user` may manage, or None for staff
    (any Specialist). Anyone else is refused."""
    if user.has_perm('main_app.view_all_reservations'):
        return None
    specialist = getattr(user, 'specialist_profile', None)
    if specialist and user.has_perm('main_app.view_specialist_reservations'):
        return specialist
    raise PermissionDenied


def _build_time_off_context(specialist, form=None):
    """Upcoming/ongoing Time Off for the profile page's "Отсъствия" section.
    `specialist` None means staff: every Specialist's entries."""
    entries = TimeOff.objects.filter(end__gt=timezone.now()).select_related('specialist')
    if specialist is not None:
        entries = entries.filter(specialist=specialist)
    return {
        'time_off_entries': list(entries),
        'time_off_form': form or TimeOffForm(specialist=specialist),
    }


class TimeOffCreateView(ProfilePage):
    """Invalid submissions re-render the whole profile page with the bound
    form, so the errors show inside the reopened modal."""
    http_method_names = ['post']

    def post(self, request, *args, **kwargs):
        form = TimeOffForm(request.POST, specialist=_time_off_scope(request.user))
        if form.is_valid():
            time_off = form.save(commit=False)
            time_off.created_by = request.user
            time_off.save()
            messages.success(request, _('Отсъствието беше добавено.'))
            return redirect('profile_page')
        return self.render_to_response(self.get_context_data(time_off_form=form))


@login_required
@require_POST
def delete_time_off(request, pk: int):
    specialist = _time_off_scope(request.user)
    entries = TimeOff.objects.all() if specialist is None else TimeOff.objects.filter(specialist=specialist)
    get_object_or_404(entries, pk=pk).delete()
    messages.success(request, _('Отсъствието беше изтрито.'))
    return redirect('profile_page')


@login_required
def download_reservation_ics(request, reservation_id):
    reservation = get_object_or_404(Reservation, pk=reservation_id)
    if reservation.user != request.user:
        raise PermissionDenied
    ics_content = build_reservation_ics(request, reservation)
    response = HttpResponse(ics_content, content_type='text/calendar; charset=utf-8')
    response['Content-Disposition'] = f'attachment; filename="reservation-{reservation.pk}.ics"'
    return response


def _get_current_proofing_reservation(user):
    return (
        Reservation.objects.filter(user=user, need_client_review=True, gallery__isnull=False)
        .select_related('gallery', 'service', 'specialist')
        .order_by('-date', '-time')
        .first()
    )


def _get_reviewable_proofing_reservation(user):
    """The proofing reservation a client can actually act on -- flagged for
    review and holding at least one photo. Shared by the profile teaser and
    the proofing page so the two can never disagree about what is reviewable.
    The non-empty check lives in the query on purpose: a newer, still-empty
    gallery must not hide an older one that does have photos waiting."""
    return (
        Reservation.objects.filter(
            user=user, need_client_review=True, gallery__isnull=False,
            gallery__images__isnull=False,
        )
        .select_related('gallery', 'service', 'specialist')
        .order_by('-date', '-time')
        .distinct()
        .first()
    )


def _get_owned_proofing_image(request, image_id):
    image = get_object_or_404(Image, pk=image_id)
    try:
        reservation = image.gallery.reservations
    except Reservation.DoesNotExist:
        raise Http404
    if reservation.user_id != request.user.id:
        raise Http404
    return image, reservation


PROOF_IMAGE_SALT = 'photo_proofing_image'
PROOF_IMAGE_MAX_AGE = 60 * 60 * 6  # 6 hours — one browsing session's worth


def _proof_image_token(image_id, user_id):
    return signing.dumps({'image_id': image_id, 'user_id': user_id}, salt=PROOF_IMAGE_SALT)


# Bump when the watermark changes: derivatives are cached by path, so a new
# version is what makes every client get a freshly watermarked copy. Older
# files stay in the image's folder and are evicted with it (signals.py).

PROOF_DERIVATIVE_VERSION = 4


# Bundled, not a system font: shared hosting has no DejaVu and Pillow's
# built-in fallback font has no Cyrillic, so client names rendered as boxes.
# The same file is the upload page's web font, so the browser preview draws
# exactly the lettering burnt in here.
WATERMARK_FONT_PATH = os.path.join(settings.BASE_DIR, 'staticfiles', 'fonts', 'DejaVuSans.ttf')


def _proof_derivative_path(image_id, user_id):
    digest = hashlib.sha256(f'{image_id}:{user_id}:{settings.SECRET_KEY}'.encode()).hexdigest()[:32]
    return f'proof_derivatives/{image_id}/{digest}-v{PROOF_DERIVATIVE_VERSION}.webp'


def _watermark_font_size(width, height):
    """Sized off the shorter side, so a landscape frame gets the same text as
    a portrait one. Sizing off the width made landscape text ~1.5x larger,
    big enough to cover faces."""
    return max(min(width, height) // 40, 14)


def _generate_proof_derivative(image, user, watermark_identifier):
    path = _proof_derivative_path(image.pk, user.pk)
    if default_storage.exists(path):
        return path

    with image.image.open('rb') as source:
        original = PILImage.open(source).convert('RGB')
        original.load()

    original.thumbnail((1600, 1600), PILImage.LANCZOS)
    width, height = original.size

    layer = PILImage.new('RGBA', (width * 2, height * 2), (0, 0, 0, 0))
    font_size = _watermark_font_size(width, height)
    try:
        font = ImageFont.truetype(WATERMARK_FONT_PATH, size=font_size)
    except OSError:
        font = ImageFont.load_default(size=font_size)
    draw = ImageDraw.Draw(layer)
    # Spacing follows the identifier's rendered width, so a long client name
    # never overprints itself and the tracking code stays legible. Rows are
    # staggered (brick pattern) so no clean diagonal strip is left bare.
    stroke = max(font_size // 14, 1)
    step_x = int(draw.textlength(watermark_identifier, font=font)) + font_size * 3
    step_y = font_size * 4
    for row, y in enumerate(range(0, layer.height, step_y)):
        offset = step_x // 2 if row % 2 else 0
        for x in range(-offset, layer.width, step_x):
            # White text with a dark outline reads on bright and dark areas alike.
            draw.text(
                (x, y), watermark_identifier, font=font, fill=(255, 255, 255, 110),
                stroke_width=stroke, stroke_fill=(0, 0, 0, 80),
            )
    layer = layer.rotate(-30, expand=False, resample=PILImage.BICUBIC)
    layer = layer.crop((width // 2, height // 2, width // 2 + width, height // 2 + height))

    watermarked = PILImage.alpha_composite(original.convert('RGBA'), layer).convert('RGB')
    buffer = BytesIO()
    watermarked.save(buffer, format='WEBP', quality=80)
    buffer.seek(0)
    default_storage.save(path, ContentFile(buffer.read()))
    return path


PROOF_URL_TTL = timedelta(minutes=15)


def _signed_proof_url(path):
    """Signed URL for a watermarked client proof, expiring in 15 minutes.

    Scoped to the proofing path on purpose: raising the backend-wide
    GS_EXPIRATION would also reshape the public marketing image URLs.
    """
    try:
        return default_storage.url(path, parameters={'expiration': PROOF_URL_TTL})
    except TypeError:
        # The active storage backend (e.g. local FileSystemStorage in dev) doesn't
        # support signed/expiring URLs — fall back to its plain url().
        logger.warning('Storage backend does not support expiring URLs; serving a non-expiring URL for %s', path)
        return default_storage.url(path)


@login_required
def serve_proof_image(request, token):
    try:
        data = signing.loads(token, salt=PROOF_IMAGE_SALT, max_age=PROOF_IMAGE_MAX_AGE)
    except signing.BadSignature:
        raise PermissionDenied

    if data['user_id'] != request.user.id:
        raise PermissionDenied

    referer = request.META.get('HTTP_REFERER')
    if referer:
        referer_host = referer.split('//', 1)[-1].split('/', 1)[0].split(':', 1)[0].lower()
        if not validate_host(referer_host, settings.ALLOWED_HOSTS):
            raise PermissionDenied

    image, reservation = _get_owned_proofing_image(request, data['image_id'])
    path = _generate_proof_derivative(image, request.user, _proof_watermark_identifier(request.user, reservation))
    return redirect(_signed_proof_url(path))


def _reject_if_finalized(reservation):
    if reservation.is_proofing_finalized:
        return JsonResponse({'success': False, 'error': _('Прегледът е финализиран.')}, status=403)
    return None


PROOF_PAGE_SIZE = 60
PROOF_FILTERS = ('all', 'marked', 'finalized')


def _proof_watermark_identifier(client, reservation):
    return f'{client.get_full_name() or client.phone_number or client.email} · #{reservation.pk}'


def _photo_proofing_context(request, reservation, image_url):
    """The Photo Proofing page's context for `reservation`, shared by the
    client's own page and the Client Preview so the two render identically.
    `image_url(image_id)` gives each photo's URL; watermarks always carry the
    reservation's client."""
    client = reservation.user
    is_finalized = reservation.is_proofing_finalized
    current_filter = request.GET.get('filter', 'all')
    if current_filter not in PROOF_FILTERS:
        current_filter = 'all'

    images = reservation.gallery.images.all()
    total_photos = images.count()
    marked_total = ImageProof.objects.filter(
        image__gallery=reservation.gallery, is_marked=True,
    ).count()

    # A photo counts as "marked" only while proofing is open, and as
    # "finalized" only once it is closed — the two tabs are the same
    # set of images seen before and after finalizing.
    if current_filter == 'marked':
        images = images.filter(proof__is_marked=True) if not is_finalized else images.none()
    elif current_filter == 'finalized':
        images = images.filter(proof__is_marked=True) if is_finalized else images.none()

    paginator = Paginator(images, PROOF_PAGE_SIZE)
    page_obj = paginator.get_page(request.GET.get('page'))

    proofs = {
        p.image_id: p for p in
        ImageProof.objects.filter(image__in=page_obj.object_list).prefetch_related('labels')
    }
    # "Кадър N" has to name the same photo whichever filter or page the
    # client is on — a comment that says "Кадър 3" is worthless if the
    # number is a position within the current page. Cheap: one id-only
    # pass over the gallery in its display order.
    frame_numbers = {
        pk: index
        for index, pk in enumerate(
            reservation.gallery.images.values_list('pk', flat=True), start=1,
        )
    }
    photos = []
    for img in page_obj.object_list:
        proof = proofs.get(img.pk)
        photos.append({
            'id': img.pk,
            'number': frame_numbers.get(img.pk),
            'url': image_url(img.pk),
            'alt': img.alt_text,
            # Drives the uncropped tile; None (dimensions not yet recorded)
            # makes the tile fall back to a 4:5 crop.
            'aspect_ratio': round(img.width / img.height, 4) if img.width and img.height else None,
            'is_marked': proof.is_marked if proof else False,
            'comment': proof.comment if proof else '',
            'label_keys': [label.pk for label in proof.labels.all()] if proof else [],
        })
    labels_config = [
        {'key': label.pk, 'name': label.name}
        for label in reservation.gallery.photo_labels.all()
    ]

    return {
        'title': _('Проверка на снимки'),
        'reservation': reservation,
        'is_finalized': is_finalized,
        'photos': photos,
        'page_obj': page_obj,
        'total_photos': total_photos,
        'marked_total': marked_total,
        'current_filter': current_filter,
        # Set by the Photo Viewer's "next page" link: open the viewer on
        # this page's first photo.
        'open_viewer': request.GET.get('viewer') == '1',
        'watermark_identifier': _proof_watermark_identifier(client, reservation),
        'labels_config': labels_config,
    }


class PhotoProofingGallery(LoginRequiredMixin, TemplateView):
    template_name = 'pages/photo_proofing.html'

    def get(self, request, *args, **kwargs):
        self.reservation = _get_reviewable_proofing_reservation(request.user)
        if not self.reservation:
            return redirect('profile_page')
        return super().get(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        user_pk = self.request.user.pk
        context.update(_photo_proofing_context(
            self.request, self.reservation,
            lambda image_id: reverse('photo_proofing_image', args=[_proof_image_token(image_id, user_pk)]),
        ))
        return context


def _get_client_preview_reservation(request, reservation_id):
    """A reservation the specialist/staff may open in Client Preview: one
    they may see, whose client is currently asked to review its Proofing
    Gallery."""
    reservation = _get_owned_reservation_for_photo_workflow(request, reservation_id)
    if not (reservation.gallery_id and reservation.need_client_review):
        raise Http404
    return reservation


class ClientPreviewView(PhotographerModeMixin, LoginRequiredMixin, TemplateView):
    """Client Preview: the client's Photo Proofing page, read-only, for the
    reservation's specialist or staff."""
    template_name = 'pages/photo_proofing.html'

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        reservation = _get_client_preview_reservation(self.request, self.kwargs['reservation_id'])
        context.update(_photo_proofing_context(
            self.request, reservation,
            lambda image_id: reverse('client_preview_image', args=[reservation.pk, image_id]),
        ))
        context['is_preview'] = True
        return context


@login_required
def serve_client_preview_image(request, reservation_id, image_id):
    """The client's own Proof Derivative (same file, same watermark), served
    to the specialist/staff opening Client Preview."""
    if not settings.IS_PHOTOGRAPHER_WEBSITE:
        raise Http404
    reservation = _get_client_preview_reservation(request, reservation_id)
    image = get_object_or_404(Image, pk=image_id, gallery_id=reservation.gallery_id)
    client = reservation.user
    path = _generate_proof_derivative(image, client, _proof_watermark_identifier(client, reservation))
    return redirect(_signed_proof_url(path))


@login_required
@require_POST
def mark_photo(request, image_id):
    image, reservation = _get_owned_proofing_image(request, image_id)
    blocked = _reject_if_finalized(reservation)
    if blocked:
        return blocked
    proof, _created = ImageProof.objects.get_or_create(image=image)
    proof.is_marked = not proof.is_marked
    proof.save(update_fields=['is_marked', 'updated_at'])
    return JsonResponse({'success': True, 'is_marked': proof.is_marked})


@login_required
@require_POST
def toggle_photo_label(request, image_id, label_id):
    image, reservation = _get_owned_proofing_image(request, image_id)
    blocked = _reject_if_finalized(reservation)
    if blocked:
        return blocked
    label = get_object_or_404(PhotoLabel, pk=label_id, gallery=reservation.gallery)
    proof, _created = ImageProof.objects.get_or_create(image=image)
    is_active = label in proof.labels.all()
    if not is_active:
        proof.labels.add(label)
    else:
        proof.labels.remove(label)
    return JsonResponse({'success': True, 'is_active': not is_active})


@login_required
@require_POST
def save_photo_comment(request, image_id):
    image, reservation = _get_owned_proofing_image(request, image_id)
    blocked = _reject_if_finalized(reservation)
    if blocked:
        return blocked
    content = request.POST.get('content', '').strip()
    if len(content) > 2000:
        return JsonResponse({'success': False, 'error': _('Бележката не може да надвишава 2000 символа.')}, status=400)
    proof, _created = ImageProof.objects.get_or_create(image=image)
    proof.comment = content
    proof.save(update_fields=['comment', 'updated_at'])
    return JsonResponse({'success': True})


@login_required
@require_POST
def finalize_photo_proofing(request):
    reservation = _get_current_proofing_reservation(request.user)
    if not reservation:
        raise Http404
    if reservation.is_proofing_finalized:
        return JsonResponse({'success': False, 'error': _('Прегледът вече е финализиран.')}, status=403)
    marked_count = ImageProof.objects.filter(image__gallery=reservation.gallery, is_marked=True).count()
    if marked_count == 0:
        return JsonResponse({'success': False, 'error': _('Маркирайте поне една снимка.')}, status=400)
    reservation.finalize_proofing()
    messages.success(request, _('Изборът ви е финализиран. Благодарим ви!'))
    if settings.IS_PHOTOGRAPHER_WEBSITE:
        send_marks_finalized_email(reservation)
    # The unmarked photos and the proof derivatives are not purged here: that
    # is ~4 storage round trips per image, which on a full gallery outlasts the
    # worker timeout. The reservation is left purge-pending (proofs_purged_at
    # NULL) and the purge_finalized_proofs management command clears it from cron.
    return JsonResponse({'success': True})


def _blocked_by_edit_window(request, reservation, error_message):
    """Ownership + 24-hour rule shared by edit/delete reservation views.
    Returns a redirect response if the change should be blocked, else None."""
    if reservation.user != request.user:
        raise PermissionDenied

    reservation_datetime = timezone.make_aware(datetime.combine(reservation.date, reservation.time))
    if reservation_datetime < timezone.now() + timedelta(hours=24):
        messages.error(request, error_message)
        return redirect('profile_page')
    return None

@booking_enabled_required
@login_required
def edit_reservation(request, pk: int):
    reservation = get_object_or_404(Reservation, pk=pk)

    blocked = _blocked_by_edit_window(
        request, reservation,
        _("Не можете да променяте резервация по-малко от 24 часа преди часа."),
    )
    if blocked:
        return blocked

    if request.method == 'POST':
        form = ReservationEditForm(request.POST, instance=reservation)

        if form.is_valid():
            form.save()
            return redirect('profile_page')
    else:
        form = ReservationEditForm(instance=reservation)

    context = {
        "form": form,
        "reservation": reservation,
    }

    return render(request, 'reservation/edit-reservation.html', context)

@booking_enabled_required
@login_required
def delete_reservation(request, pk: int):
    reservation = get_object_or_404(Reservation, pk=pk)

    blocked = _blocked_by_edit_window(
        request, reservation,
        _("Не можете да отменяте резервация по-малко от 24 часа преди часа."),
    )
    if blocked:
        return blocked

    form = ReservationDeleteForm(instance=reservation)

    if request.method == 'POST':
        reservation.change_status(Reservation.STATUS_DELETED, user=request.user)
        messages.success(request, _("Резервацията беше отменена успешно."))
        return redirect('profile_page')

    context = {
        "reservation": reservation,
        "form": form,
    }

    return render(request, 'reservation/delete-reservation.html', context)


class GalleryView(TemplateView):
    template_name = 'pages/gallery.html'

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx['is_photographer_website'] = settings.IS_PHOTOGRAPHER_WEBSITE
        ctx['albums'] = list(
            Gallery.objects.filter(gallery_type=Gallery.TYPE_ALBUM)
            .order_by('order').prefetch_related('images')
        )
        return ctx


class GalleryAlbumView(TemplateView):
    template_name = 'pages/gallery_album.html'

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx['is_photographer_website'] = settings.IS_PHOTOGRAPHER_WEBSITE
        album = get_object_or_404(Gallery, slug=kwargs['slug'], gallery_type=Gallery.TYPE_ALBUM)
        ctx['album'] = album
        ctx['photos'] = album.images.order_by('order')
        return ctx

