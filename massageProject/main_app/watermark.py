"""Watermark Settings (CONTEXT.md): the choices, ranges and presets.

The one place these values live, so the server-side renderer and the
browser preview on the proofing upload page draw the same watermark.
"""
from django.utils.translation import gettext_lazy as _

PLACEMENT_TILED = 'tiled'
PLACEMENT_CENTER = 'center'
PLACEMENT_CORNER = 'corner'
PLACEMENT_CHOICES = [
    (PLACEMENT_TILED, _('По цялата снимка')),
    (PLACEMENT_CENTER, _('Веднъж в центъра')),
    (PLACEMENT_CORNER, _('В ъгъла')),
]

DENSITY_SPARSE = 'sparse'
DENSITY_NORMAL = 'normal'
DENSITY_DENSE = 'dense'
DENSITY_CHOICES = [
    (DENSITY_SPARSE, _('Рядко')),
    (DENSITY_NORMAL, _('Нормално')),
    (DENSITY_DENSE, _('Гъсто')),
]

TEXT_SIZE_SMALL = 'small'
TEXT_SIZE_MEDIUM = 'medium'
TEXT_SIZE_LARGE = 'large'
TEXT_SIZE_CHOICES = [
    (TEXT_SIZE_SMALL, _('Малък')),
    (TEXT_SIZE_MEDIUM, _('Среден')),
    (TEXT_SIZE_LARGE, _('Голям')),
]

MAX_SIZE_CHOICES = [(1200, '1200 px'), (1600, '1600 px'), (2048, '2048 px')]

OPACITY_MIN = 10
OPACITY_MAX = 60
EXTRA_TEXT_MAX_LENGTH = 40

# Rendering factors, relative to the base font size (shorter side / 40).
# Standard (medium, normal) is today's look: gaps of 3x the font size between
# repeats on a row and 4x between rows.
TEXT_SIZE_SCALE = {TEXT_SIZE_SMALL: 0.65, TEXT_SIZE_MEDIUM: 1, TEXT_SIZE_LARGE: 1.6}
DENSITY_SPACING = {  # (gap after each repeat, row step), in font sizes
    DENSITY_SPARSE: (6, 7),
    DENSITY_NORMAL: (3, 4),
    DENSITY_DENSE: (1.5, 2.5),
}
# Font size of the single centred / corner mark, relative to the tiled one.
CENTER_SCALE = 2.6
CORNER_SCALE = 1.1

PRESET_SUBTLE = 'subtle'
PRESET_STANDARD = 'standard'
PRESET_STRONG = 'strong'
# A preset fixes the look only; largest client size and extra text are
# chosen separately and never make a gallery "custom".
PRESETS = {
    PRESET_SUBTLE: {
        'placement': PLACEMENT_TILED, 'density': DENSITY_SPARSE,
        'text_size': TEXT_SIZE_SMALL, 'opacity': 25,
    },
    PRESET_STANDARD: {
        'placement': PLACEMENT_TILED, 'density': DENSITY_NORMAL,
        'text_size': TEXT_SIZE_MEDIUM, 'opacity': 43,
    },
    PRESET_STRONG: {
        'placement': PLACEMENT_TILED, 'density': DENSITY_DENSE,
        'text_size': TEXT_SIZE_LARGE, 'opacity': 55,
    },
}
# The upload page's preset cards, in order: (preset, name, description).
PRESET_CARDS = [
    (PRESET_SUBTLE, _('Дискретен'), _('Рядък и прозрачен, снимката се вижда най-добре')),
    (PRESET_STANDARD, _('Стандартен'), _('Препоръчваме го за повечето фотосесии')),
    (PRESET_STRONG, _('Силен'), _('Гъст и плътен, трудно се премахва')),
]
DEFAULT_PRESET = PRESET_STANDARD
DEFAULT_MAX_SIZE = 1600

# Model fields shared by SiteConfiguration (studio defaults) and Gallery.
SETTING_FIELDS = (
    'watermark_placement', 'watermark_density', 'watermark_text_size',
    'watermark_opacity', 'watermark_max_size', 'watermark_extra_text',
)


def matching_preset(wm_settings):
    """The preset whose look these Watermark Settings (shaped as `settings_of`
    returns them) have, or None when they are custom."""
    look = {
        'placement': wm_settings['watermark_placement'],
        'density': wm_settings['watermark_density'],
        'text_size': wm_settings['watermark_text_size'],
        'opacity': wm_settings['watermark_opacity'],
    }
    for key, preset in PRESETS.items():
        if preset == look:
            return key
    return None


def settings_of(obj):
    """The Watermark Settings of a SiteConfiguration or Gallery, as field kwargs."""
    return {field: getattr(obj, field) for field in SETTING_FIELDS}
