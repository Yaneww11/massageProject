"""Proof Derivatives (CONTEXT.md): the watermarked copies a Proofing Gallery
stores instead of the original (ADR 0007).

`render_proof_derivative` is the one server-side watermark renderer. The
browser preview (staticfiles/js/watermark-settings.js) mirrors its geometry,
so change both together:

- font size: shorter side / 40 (at least 14) x text size scale, x CENTER_SCALE
  or CORNER_SCALE for a single mark, rounded half up to whole pixels;
- tiled: rows `row_step` font sizes apart on a square of side 2 x ceil(half
  the diagonal) centred on the photo; each row starts at 0, odd rows half a
  step to the left; repeats `text width + gap` apart; then rotated 30°
  clockwise about the photo's centre (W // 2, H // 2);
- centre: one mark at the photo's centre, rotated the same way;
- corner: one mark, right edge at W - font size, middle at H - font size;
- text is anchored at its left/centre/right edge and vertical middle
  (Pillow anchors "lm", "mm", "rm"); white fill at opacity, dark outline of
  max(font size // 14, 1) px at opacity x 80/110.
"""
import math
import os
from dataclasses import dataclass
from io import BytesIO

from PIL import Image as PILImage, ImageDraw, ImageFont, ImageOps
from django.conf import settings

from massageProject.main_app import watermark

# Bundled, not a system font: shared hosting has no DejaVu and Pillow's
# built-in fallback font has no Cyrillic, so client names rendered as boxes.
# The same file is the upload page's web font, so the browser preview draws
# exactly the lettering burnt in here.
WATERMARK_FONT_PATH = os.path.join(settings.BASE_DIR, 'staticfiles', 'fonts', 'DejaVuSans.ttf')

THUMBNAIL_SIZE = 480
WEBP_QUALITY = 80
# Pillow angles are counter-clockwise, so -30 tilts the text down to the right.
ROTATION_DEGREES = -30
# The outline is a little fainter than the fill (80 vs 110 out of 255 in the
# Standard look), so the text reads on bright and dark areas alike.
STROKE_ALPHA_RATIO = 80 / 110


# The Standard preset at the old fixed 1600 px: the look every proof had
# before Watermark Settings existed.
_STANDARD = watermark.PRESETS[watermark.PRESET_STANDARD]
STANDARD_SETTINGS = {
    'watermark_placement': _STANDARD['placement'],
    'watermark_density': _STANDARD['density'],
    'watermark_text_size': _STANDARD['text_size'],
    'watermark_opacity': _STANDARD['opacity'],
    'watermark_max_size': watermark.DEFAULT_MAX_SIZE,
    'watermark_extra_text': '',
}


@dataclass(frozen=True)
class ProofDerivative:
    viewer: bytes      # WebP for the Photo Viewer, fit to the largest client size
    thumbnail: bytes   # WebP for the grid, THUMBNAIL_SIZE on the longer side
    size: tuple        # (width, height) of `viewer`


def client_display_name(user):
    """How a client is named on a watermark: full name, else phone, else email."""
    return user.get_full_name() or user.phone_number or user.email


def client_identity(client, reservation):
    """The part of the watermark that names who the proofs were made for."""
    return f'{client_display_name(client)} · #{reservation.pk}'


def watermark_font_size(width, height):
    """Sized off the shorter side, so a landscape frame gets the same text as
    a portrait one. Sizing off the width made landscape text ~1.5x larger,
    big enough to cover faces."""
    return max(min(width, height) // 40, 14)


def render_proof_derivative(source, identity, wm_settings):
    """Resize, watermark and encode one photo.

    `source` is anything Pillow can open (a path or a binary file object).
    `identity` is the client's identity (see `client_identity`).
    `wm_settings` maps the Watermark Settings fields (`watermark.SETTING_FIELDS`)
    to values, as `watermark.settings_of(gallery)` returns them.

    Raises Pillow's errors (OSError, `PIL.UnidentifiedImageError`,
    `PIL.Image.DecompressionBombError`, ...) for a file it cannot decode.
    """
    max_size = wm_settings['watermark_max_size']
    with PILImage.open(source) as opened:
        # JPEG only: decode at a reduced scale when the photo is at least
        # twice the target size, which makes a 24 MP frame several times faster.
        opened.draft('RGB', (max_size, max_size))
        image = ImageOps.exif_transpose(opened).convert('RGB')
    image.thumbnail((max_size, max_size), PILImage.Resampling.LANCZOS)

    text = identity
    if wm_settings['watermark_extra_text']:
        text = f"{identity} · {wm_settings['watermark_extra_text']}"
    viewer = PILImage.alpha_composite(
        image.convert('RGBA'), _watermark_layer(image.size, text, wm_settings),
    ).convert('RGB')

    thumbnail = viewer.copy()
    thumbnail.thumbnail((THUMBNAIL_SIZE, THUMBNAIL_SIZE), PILImage.Resampling.LANCZOS)
    return ProofDerivative(viewer=_webp(viewer), thumbnail=_webp(thumbnail), size=viewer.size)


def _webp(image):
    buffer = BytesIO()
    image.save(buffer, format='WEBP', quality=WEBP_QUALITY)
    return buffer.getvalue()


def _font(size):
    try:
        return ImageFont.truetype(WATERMARK_FONT_PATH, size=size)
    except OSError:
        return ImageFont.load_default(size=size)


def _round_half_up(value):
    # Not round(): Python rounds halves to even, the browser's Math.round up.
    return max(1, math.floor(value + 0.5))


def _watermark_layer(size, text, wm_settings):
    """A transparent RGBA layer of `size` holding only the watermark."""
    width, height = size
    base = watermark_font_size(width, height) * watermark.TEXT_SIZE_SCALE[wm_settings['watermark_text_size']]
    alpha = round(255 * wm_settings['watermark_opacity'] / 100)
    fill = (255, 255, 255, alpha)
    stroke_fill = (0, 0, 0, round(alpha * STROKE_ALPHA_RATIO))
    placement = wm_settings['watermark_placement']

    if placement == watermark.PLACEMENT_CORNER:
        font_size = _round_half_up(base * watermark.CORNER_SCALE)
        layer = PILImage.new('RGBA', size, (0, 0, 0, 0))
        _draw(ImageDraw.Draw(layer), (width - font_size, height - font_size), text,
              _font(font_size), fill, stroke_fill, anchor='rm')
        return layer

    # Drawn upright on a square around the photo's centre, then rotated and
    # cropped back, so the rotated text still reaches every corner.
    radius = math.ceil(math.hypot(width, height) / 2)
    layer = PILImage.new('RGBA', (radius * 2, radius * 2), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    if placement == watermark.PLACEMENT_CENTER:
        font = _font(_round_half_up(base * watermark.CENTER_SCALE))
        _draw(draw, (radius, radius), text, font, fill, stroke_fill, anchor='mm')
    else:
        # Spacing follows the text's rendered width, so a long client name
        # never overprints itself. Rows are staggered (brick pattern) so no
        # clean diagonal strip is left bare.
        gap, row_step = watermark.DENSITY_SPACING[wm_settings['watermark_density']]
        font_size = _round_half_up(base)
        font = _font(font_size)
        step_x = draw.textlength(text, font=font) + gap * font_size
        step_y = row_step * font_size
        for row in range(math.ceil(2 * radius / step_y) + 1):
            x = -step_x / 2 if row % 2 else 0
            while x < 2 * radius:
                _draw(draw, (x, row * step_y), text, font, fill, stroke_fill, anchor='lm')
                x += step_x
    layer = layer.rotate(ROTATION_DEGREES, resample=PILImage.Resampling.BICUBIC)
    left, top = radius - width // 2, radius - height // 2
    return layer.crop((left, top, left + width, top + height))


def _draw(draw, xy, text, font, fill, stroke_fill, anchor):
    draw.text(
        xy, text, font=font, fill=fill, anchor=anchor,
        stroke_width=max(int(font.size // 14), 1), stroke_fill=stroke_fill,
    )
