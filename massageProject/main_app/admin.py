import csv
import json
from django import forms
from django.contrib import admin, messages
from django.contrib.admin.models import LogEntry
from django.core.exceptions import ValidationError
from django.db.models import Max
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.html import format_html
from django.utils import timezone
from django.utils.translation import gettext, gettext_lazy as _

from unfold.admin import ModelAdmin, TabularInline
from unfold.contrib.forms.widgets import WysiwygWidget
from unfold.decorators import action
from modeltranslation.admin import TabbedTranslationAdmin

from massageProject.main_app.models import (
    Service, Image, Gallery, HomePage,
    BusinessInfo, Specialist, WorkingHours, Reservation, Comment,
    BusinessWorkingHours, ServiceGroup,
    SiteConfiguration, PhotoLabel, TimeOff,
)
from massageProject.main_app.forms import MultipleFileField
from massageProject.main_app.theme import COLOR_PRESETS, contrast_ratio

# --- Forms ---

class GalleryBulkImageUploadForm(forms.Form):
    images = MultipleFileField(
        label=_('Снимки'),
        # This surface is not chunked, so a large single batch will still hit
        # the request timeout. The photographer workflow is the one built for
        # a whole gallery at once.
        help_text=_('Качвайте на групи по около 20 снимки.'),
    )

# --- Actions ---

@admin.action(description=_('Export selected reservations to CSV'))
def export_reservations_csv(modeladmin, request, queryset):
    response = HttpResponse(content_type='text/csv')
    response['Content-Disposition'] = f'attachment; filename="reservations_{timezone.now().date()}.csv"'
    
    writer = csv.writer(response)
    writer.writerow(['ID', 'User', 'Service', 'Specialist', 'Date', 'Time', 'Additional Text'])

    for obj in queryset.select_related('user', 'service', 'specialist'):
        writer.writerow([obj.id, obj.user.get_full_name(), obj.service.name, obj.specialist.name, obj.date, obj.time, obj.additional_text])

    return response

@admin.action(description=_('Mark selected comments as reviewed'))
def mark_as_reviewed(modeladmin, request, queryset):
    queryset.update(is_reviewed=True)

def _bulk_change_status(modeladmin, request, queryset, new_status):
    skipped = queryset.filter(status=Reservation.STATUS_DELETED).count()
    # A single UPDATE instead of per-row change_status()/full_clean(): safe
    # here because the target status is never 'active', so clean() would
    # only ever hit its early-return branch anyway.
    queryset.exclude(status=Reservation.STATUS_DELETED).update(
        status=new_status,
        status_updated_at=timezone.now(),
        status_updated_by=request.user,
    )
    if skipped:
        modeladmin.message_user(
            request,
            _('Пропуснати %(count)d отказани резервации (не могат да бъдат маркирани).') % {'count': skipped},
            level=messages.WARNING,
        )

@admin.action(description=_('Маркирай като Завършена'))
def mark_as_completed(modeladmin, request, queryset):
    _bulk_change_status(modeladmin, request, queryset, Reservation.STATUS_COMPLETED)

@admin.action(description=_('Маркирай като Не се е явил'))
def mark_as_noshow(modeladmin, request, queryset):
    _bulk_change_status(modeladmin, request, queryset, Reservation.STATUS_NOSHOW)

@admin.action(description=_('Отключи прегледа на снимки'))
def unlock_photo_proofing(modeladmin, request, queryset):
    for reservation in queryset:
        # Delivered finals must remain untouched even if a bookkeeping
        # correction later reopens proofing (story 28) — skip reservations
        # whose finals are already delivered.
        if reservation.is_proofing_finalized and not reservation.finals_delivered_at:
            reservation.unlock_proofing()

# --- Filters ---

class ReservationDateFilter(admin.SimpleListFilter):
    title = _('Времеви период')
    parameter_name = 'timeframe'

    def lookups(self, request, modeladmin):
        return (
            ('today', _('Днес')),
            ('upcoming', _('Предстоящи')),
            ('past', _('Минали')),
        )

    def queryset(self, request, queryset):
        today = timezone.localdate()
        if self.value() == 'today':
            return queryset.filter(date=today)
        if self.value() == 'upcoming':
            return queryset.filter(date__gt=today)
        if self.value() == 'past':
            return queryset.filter(date__lt=today)

# --- Admin Classes ---

@admin.register(ServiceGroup)
class ServiceGroupAdmin(ModelAdmin, TabbedTranslationAdmin):
    list_display = ('name', 'order')
    list_editable = ('order',)


@admin.register(Service)
class ServiceAdmin(ModelAdmin, TabbedTranslationAdmin):
    list_display = ('name', 'price', 'duration_in_minutes', 'home_page', 'group', 'updated_at')
    search_fields = ('name', 'short_description')
    list_filter = ('home_page', 'group', 'price', 'duration_in_minutes')
    list_editable = ('price', 'duration_in_minutes', 'home_page')
    list_filter_sheet = True
    readonly_fields = ('updated_at',)

    fieldsets = (
        (_('Основна информация'), {'fields': ('name', 'short_description', 'description')}),
        (_('Цена и Продължителност'), {'fields': ('price', 'duration_in_minutes')}),
        (_('Медия и Видимост'), {'fields': ('image', 'home_page', 'group', 'updated_at')}),
    )

    RICH_TEXT_FIELDS = ('description', 'description_bg', 'description_en')

    def formfield_for_dbfield(self, db_field, request, **kwargs):
        formfield = super().formfield_for_dbfield(db_field, request, **kwargs)
        if db_field.name in self.RICH_TEXT_FIELDS:
            formfield.widget = WysiwygWidget()
        return formfield

    def display_image(self, obj):
        if obj.image:
            return format_html('<img src="{}" style="width: 50px; height: 50px; object-fit: cover; border-radius: 4px;" />', obj.image.url)
        return _("Няма снимка")
    display_image.short_description = _('Преглед')

@admin.register(Specialist)
class SpecialistAdmin(ModelAdmin, TabbedTranslationAdmin):
    list_display = ('name', 'phone_number', 'email', 'user')
    search_fields = ('name', 'email', 'phone_number')
    autocomplete_fields = ('user',)

@admin.register(WorkingHours)
class WorkingHoursAdmin(ModelAdmin):
    list_display = ('specialist', 'get_day_display', 'start_time', 'end_time')
    list_filter = ('day_of_week', 'specialist')
    list_editable = ('start_time', 'end_time')
    ordering = ('specialist', 'day_of_week')
    list_filter_sheet = True

    def get_day_display(self, obj):
        return dict(WorkingHours.DAYS_OF_WEEK).get(obj.day_of_week)
    get_day_display.short_description = _('Ден')

@admin.register(TimeOff)
class TimeOffAdmin(ModelAdmin):
    list_display = ('specialist', 'start', 'end', 'note', 'created_by')
    list_filter = ('specialist',)
    readonly_fields = ('created_by', 'created_at')

    def save_model(self, request, obj, form, change):
        if not change:
            obj.created_by = request.user
        super().save_model(request, obj, form, change)

@admin.register(Reservation)
class ReservationAdmin(ModelAdmin):
    list_display = ('date', 'time', 'get_client_name', 'service', 'specialist', 'status', 'status_updated_at', 'need_client_review', 'phase_badge')
    list_filter = ('status', ReservationDateFilter, 'specialist', 'service', 'date', 'need_client_review', 'proofing_finalized_at')
    search_fields = ('user__phone_number', 'user__first_name', 'user__last_name', 'service__name')
    date_hierarchy = 'date'
    actions = [export_reservations_csv, mark_as_completed, mark_as_noshow, unlock_photo_proofing]
    readonly_fields = (
        'updated_at', 'status_updated_at', 'status_updated_by', 'proofing_finalized_at',
        'phase_badge',
    )
    list_filter_sheet = True

    fieldsets = (
        (_('Детайли за резервацията'), {'fields': ('date', 'time', 'user', 'status')}),
        (_('Информация за услугата'), {'fields': ('service', 'specialist')}),
        (_('Допълнителни бележки'), {'fields': ('additional_text',)}),
        (_('Системен одит'), {'fields': ('updated_at', 'status_updated_at', 'status_updated_by', 'proofing_finalized_at'), 'classes': ('collapse',)}),
        (_('Галерия за преглед'), {'fields': ('gallery', 'need_client_review')}),
        (_('Финални снимки'), {'fields': ('finals_delivered_at', 'phase_badge')}),
    )

    def get_client_name(self, obj):
        return obj.user.get_full_name() or obj.user.phone_number or obj.user.email
    get_client_name.short_description = _('Клиент')

    def phase_badge(self, obj):
        return obj.phase_display
    phase_badge.short_description = _('Фаза')

    def get_queryset(self, request):
        return Reservation.all_objects.all()

    GALLERY_FIELD_TYPES = {'gallery': Gallery.TYPE_PROOFING}

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        if db_field.name in self.GALLERY_FIELD_TYPES:
            unused = Gallery.objects.filter(
                gallery_type=self.GALLERY_FIELD_TYPES[db_field.name],
                home_page__isnull=True, reservations__isnull=True,
            )
            object_id = request.resolver_match.kwargs.get('object_id')
            if object_id:
                current_id = Reservation.all_objects.filter(pk=object_id).values_list(db_field.name + '_id', flat=True).first()
                if current_id:
                    unused = Gallery.objects.filter(pk=current_id) | unused
            kwargs['queryset'] = unused.distinct()
        return super().formfield_for_foreignkey(db_field, request, **kwargs)

    def _saves_without_validation(self, request):
        return request.user.is_superuser and '_save_without_validation' in request.POST

    def get_form(self, request, obj=None, **kwargs):
        form_class = super().get_form(request, obj, **kwargs)
        if not self._saves_without_validation(request):
            return form_class

        class SkipValidationForm(form_class):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                self.instance._skip_validation = True

        return SkipValidationForm

    def construct_change_message(self, request, form, formsets, add=False):
        message = super().construct_change_message(request, form, formsets, add)
        if not self._saves_without_validation(request):
            return message
        rendered = LogEntry(change_message=json.dumps(message)).get_change_message()
        note = gettext('Запазено без валидация')
        return f'{rendered} ({note})'.strip()

    def save_model(self, request, obj, form, change):
        if 'status' in form.changed_data:
            # Route through the model's own change_status() so audit
            # stamping stays in one place instead of being reimplemented here.
            obj.change_status(obj.status, user=request.user)
        else:
            super().save_model(request, obj, form, change)
        if self._saves_without_validation(request):
            messages.warning(request, _('Резервацията е запазена без валидация.'))

@admin.register(Comment)
class CommentAdmin(ModelAdmin):
    list_display = ('author', 'content_truncated', 'created_at', 'is_reviewed')
    list_filter = ('is_reviewed', 'created_at')
    search_fields = ('author', 'content')
    ordering = ('is_reviewed', '-created_at')
    actions = [mark_as_reviewed]
    list_editable = ('is_reviewed',)
    list_filter_sheet = True

    def content_truncated(self, obj):
        return obj.content[:50] + '...' if len(obj.content) > 50 else obj.content
    content_truncated.short_description = _('Съдържание')

@admin.register(Image)
class ImageAdmin(ModelAdmin, TabbedTranslationAdmin):
    list_display = ('display_image', 'gallery', 'alt_text', 'order')
    list_editable = ('order',)
    list_filter = ('gallery',)
    search_fields = ('alt_text',)

    def display_image(self, obj):
        if obj.image:
            return format_html('<img src="{}" style="width: 80px; height: 50px; object-fit: cover;" />', obj.image.url)
        return _("Няма изображение")
    display_image.short_description = _('Преглед')


class ImageInline(TabularInline):
    model = Image
    extra = 1
    fields = ('image', 'crop_position', 'alt_text', 'order')


class PhotoLabelInline(TabularInline):
    model = PhotoLabel
    extra = 1
    fields = ('name', 'order')


@admin.register(Gallery)
class GalleryAdmin(ModelAdmin, TabbedTranslationAdmin):
    list_display = ('__str__', 'gallery_type', 'order', 'photo_count')
    list_editable = ('order',)
    list_filter = ('gallery_type',)
    prepopulated_fields = {'slug': ('title_bg',)}
    inlines = [ImageInline, PhotoLabelInline]
    fields = ('gallery_type', 'title', 'slug', 'description', 'order')
    actions_detail = ['bulk_upload_images']

    def photo_count(self, obj):
        return obj.photo_count
    photo_count.short_description = _('Брой снимки')

    @action(description=_('Качване на много снимки'), permissions=['change'])
    def bulk_upload_images(self, request, object_id, *args, **kwargs):
        gallery = get_object_or_404(Gallery, pk=object_id)
        image_validator = forms.ImageField()

        if request.method == 'POST':
            form = GalleryBulkImageUploadForm(request.POST, request.FILES)
            if form.is_valid():
                # Album and homepage galleries are curated here, so this is the
                # only place their cap can be enforced. Checked once against the
                # gallery's current count, before any partial write.
                cap = gallery.image_cap
                if gallery.images.count() + len(form.cleaned_data['images']) > cap:
                    form.add_error('images', _(
                        'Галерията може да съдържа най-много %(cap)d снимки.'
                    ) % {'cap': cap})
                else:
                    max_order = gallery.images.aggregate(Max('order'))['order__max']
                    next_order = (max_order + 1) if max_order is not None else 0
                    uploaded = 0
                    for uploaded_file in form.cleaned_data['images']:
                        try:
                            image_validator.clean(uploaded_file)
                            image = Image(gallery=gallery, image=uploaded_file, order=next_order)
                            image.full_clean()
                            image.save()
                        except ValidationError as exc:
                            messages.error(
                                request,
                                _('Пропусната %(name)s: %(error)s') % {
                                    'name': uploaded_file.name,
                                    'error': '; '.join(exc.messages),
                                },
                            )
                            continue
                        uploaded += 1
                        next_order += 1
                    if uploaded:
                        messages.success(request, _('Качени %(count)d снимки.') % {'count': uploaded})
                    return redirect('admin:main_app_gallery_change', gallery.pk)
        else:
            form = GalleryBulkImageUploadForm()

        context = {
            **self.admin_site.each_context(request),
            'title': _('Качване на много снимки'),
            'opts': self.model._meta,
            'gallery': gallery,
            'form': form,
        }
        return render(request, 'admin/main_app/gallery/bulk_upload_images.html', context)


class BusinessWorkingHoursInline(TabularInline):
    model = BusinessWorkingHours
    extra = 1
    fields = ('day_label', 'hours', 'order')

@admin.register(HomePage)
class HomePageAdmin(ModelAdmin, TabbedTranslationAdmin):
    list_display = ('brand_name_display',)
    inlines = [BusinessWorkingHoursInline]
    fieldsets = (
        (None, {'fields': ('brand_name', 'logo', 'description', 'footer_tagline', 'gallery')}),
        (_('Политика за поверителност'), {'fields': ('privacy_policy_content',), 'classes': ('collapse',)}),
    )
    RICH_TEXT_FIELDS = ('brand_name', 'brand_name_bg', 'brand_name_en')

    def formfield_for_dbfield(self, db_field, request, **kwargs):
        formfield = super().formfield_for_dbfield(db_field, request, **kwargs)
        if db_field.name in self.RICH_TEXT_FIELDS:
            formfield.widget = WysiwygWidget()
        return formfield

    def brand_name_display(self, obj):
        return obj.brand_name_plain
    brand_name_display.short_description = _('Име на бранда')

@admin.register(BusinessInfo)
class BusinessInfosAdmin(ModelAdmin, TabbedTranslationAdmin):
    list_display = ('display_image', 'name', 'address', 'phone')
    list_filter_sheet = True
    DESCRIPTION_FIELDS = ('description', 'description_bg', 'description_en')

    def display_image(self, obj):
        if obj.main_image:
            return format_html('<img src="{}" style="width: 80px; height: 50px; object-fit: cover;" />', obj.main_image.url)
        return _("Няма изображение")
    display_image.short_description = _('Основна снимка')

    def formfield_for_dbfield(self, db_field, request, **kwargs):
        formfield = super().formfield_for_dbfield(db_field, request, **kwargs)
        if db_field.name in self.DESCRIPTION_FIELDS:
            formfield.widget = WysiwygWidget()
        return formfield

@admin.register(SiteConfiguration)
class SiteConfigurationAdmin(ModelAdmin, TabbedTranslationAdmin):
    COLOR_FIELDS = (
        'primary_color', 'primary_light_color', 'secondary_color',
        'accent_color', 'background_color', 'text_color', 'text_muted_color',
        'border_color', 'surface_sunken_color', 'surface_paper_color',
        'surface_raised_color', 'active_bg_color',
    )

    CONTRAST_PAIRS = (
        ('text_color', 'background_color'),
        ('primary_color', 'background_color'),
        ('text_color', 'surface_paper_color'),
        ('text_color', 'surface_sunken_color'),
    )

    fieldsets = (
        (_('Тема — цветове'), {'fields': (
            'color_preset',
            'primary_color', 'primary_light_color', 'secondary_color',
            'accent_color', 'background_color', 'text_color', 'text_muted_color',
            'border_color', 'surface_sunken_color', 'surface_paper_color',
            'surface_raised_color', 'active_bg_color',
        )}),
        (_('Типография и стил'), {'fields': ('font_pair', 'style_preset', 'hero_variant')}),
        (_('Терминология'), {'fields': (
            'service_singular', 'service_plural',
            'specialist_singular', 'specialist_plural',
        )}),
        (_('Функционалности'), {'fields': ('booking_enabled', 'comments_enabled', 'google_login_enabled')}),
        (_('Воден знак при преглед на снимки'), {'fields': (
            'watermark_placement', 'watermark_density', 'watermark_text_size',
            'watermark_opacity', 'watermark_max_size', 'watermark_extra_text',
        )}),
        (_('Защита на снимките'), {'fields': ('block_image_saving',)}),
        (_('Имейли'), {'fields': ('email_logo', 'email_reply_to', 'email_signature')}),
    )

    def formfield_for_dbfield(self, db_field, request, **kwargs):
        formfield = super().formfield_for_dbfield(db_field, request, **kwargs)
        if db_field.name in self.COLOR_FIELDS:
            formfield.widget = forms.TextInput(attrs={'type': 'color'})
        return formfield

    def has_add_permission(self, request):
        return not SiteConfiguration.objects.exists()

    def has_delete_permission(self, request, obj=None):
        return False

    def save_model(self, request, obj, form, change):
        if 'color_preset' in form.changed_data and obj.color_preset != 'custom':
            preset = COLOR_PRESETS.get(obj.color_preset)
            if preset:
                for field, value in preset.items():
                    if field != 'label':
                        setattr(obj, field, value)
        elif change and any(f in form.changed_data for f in self.COLOR_FIELDS):
            obj.color_preset = 'custom'

        super().save_model(request, obj, form, change)

        for field_a, field_b in self.CONTRAST_PAIRS:
            ratio = contrast_ratio(getattr(obj, field_a), getattr(obj, field_b))
            if ratio < 4.5:
                messages.warning(
                    request,
                    _(
                        'Ниска контрастност между "%(a)s" и "%(b)s" (%(ratio).1f:1, препоръчително поне '
                        '4.5:1) — текстът може да е трудно четим.'
                    ) % {
                        'a': obj._meta.get_field(field_a).verbose_name,
                        'b': obj._meta.get_field(field_b).verbose_name,
                        'ratio': ratio,
                    },
                )
