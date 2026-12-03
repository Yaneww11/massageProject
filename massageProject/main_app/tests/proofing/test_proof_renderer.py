from io import BytesIO

from PIL import Image as PILImage, ImageChops
from django.test import SimpleTestCase

from massageProject.main_app import watermark
from massageProject.main_app.proof_derivative import render_proof_derivative


def _jpeg(size, color=(128, 128, 128)):
    buffer = BytesIO()
    PILImage.new('RGB', size, color=color).save(buffer, format='JPEG', quality=95)
    buffer.seek(0)
    return buffer


def _settings(**overrides):
    values = {
        'watermark_placement': watermark.PLACEMENT_TILED,
        'watermark_density': watermark.DENSITY_NORMAL,
        'watermark_text_size': watermark.TEXT_SIZE_MEDIUM,
        'watermark_opacity': 43,
        'watermark_max_size': 1600,
        'watermark_extra_text': '',
    }
    values.update(overrides)
    return values


def _open(data):
    image = PILImage.open(BytesIO(data))
    image.load()
    return image


def _difference(image, color=(128, 128, 128)):
    """Per-pixel distance from the plain, unwatermarked colour."""
    plain = PILImage.new('RGB', image.size, color=color)
    return ImageChops.difference(image.convert('RGB'), plain).convert('L')


def _watermarked_share(image, box=None):
    """Share of pixels the watermark visibly changed (WebP noise stays < 12)."""
    diff = _difference(image)
    if box:
        diff = diff.crop(box)
    histogram = diff.histogram()
    return sum(histogram[12:]) / sum(histogram)


TEXT = 'Мария Петрова · #42'


class RenderProofDerivativeTest(SimpleTestCase):
    def test_viewer_copy_is_webp_fit_to_the_largest_client_size(self):
        result = render_proof_derivative(_jpeg((3000, 2000)), TEXT, _settings(watermark_max_size=1200))
        viewer = _open(result.viewer)
        self.assertEqual(viewer.format, 'WEBP')
        self.assertEqual(viewer.size, (1200, 800))
        self.assertEqual(result.size, (1200, 800))

    def test_thumbnail_is_a_480px_webp(self):
        result = render_proof_derivative(_jpeg((2000, 3000)), TEXT, _settings())
        thumbnail = _open(result.thumbnail)
        self.assertEqual(thumbnail.format, 'WEBP')
        self.assertEqual(thumbnail.size, (320, 480))

    def test_a_small_photo_is_not_enlarged(self):
        result = render_proof_derivative(_jpeg((800, 600)), TEXT, _settings())
        self.assertEqual(_open(result.viewer).size, (800, 600))

    def test_both_files_carry_the_watermark(self):
        result = render_proof_derivative(_jpeg((2400, 1600)), TEXT, _settings())
        self.assertGreater(_watermarked_share(_open(result.viewer)), 0.05)
        self.assertGreater(_watermarked_share(_open(result.thumbnail)), 0.02)

    def test_tiled_watermark_reaches_every_corner(self):
        viewer = _open(render_proof_derivative(_jpeg((2400, 1600)), TEXT, _settings()).viewer)
        w, h = viewer.size
        q = 300
        for box in [(0, 0, q, q), (w - q, 0, w, q), (0, h - q, q, h), (w - q, h - q, w, h)]:
            self.assertGreater(_watermarked_share(viewer, box), 0.02, box)

    def test_corner_placement_marks_only_the_bottom_right(self):
        viewer = _open(render_proof_derivative(
            _jpeg((2400, 1600)), TEXT, _settings(watermark_placement=watermark.PLACEMENT_CORNER),
        ).viewer)
        w, h = viewer.size
        self.assertEqual(_watermarked_share(viewer, (0, 0, w // 2, h // 2)), 0)
        self.assertGreater(_watermarked_share(viewer, (w // 2, h * 3 // 4, w, h)), 0.01)

    def test_centre_placement_leaves_the_corners_clean(self):
        viewer = _open(render_proof_derivative(
            _jpeg((2400, 1600)), TEXT, _settings(watermark_placement=watermark.PLACEMENT_CENTER),
        ).viewer)
        w, h = viewer.size
        self.assertEqual(_watermarked_share(viewer, (0, 0, 150, 150)), 0)
        self.assertGreater(_watermarked_share(viewer, (w // 4, h // 4, w * 3 // 4, h * 3 // 4)), 0.02)

    def test_denser_tiling_covers_more_of_the_photo(self):
        sparse = render_proof_derivative(
            _jpeg((2400, 1600)), TEXT, _settings(watermark_density=watermark.DENSITY_SPARSE),
        )
        dense = render_proof_derivative(
            _jpeg((2400, 1600)), TEXT, _settings(watermark_density=watermark.DENSITY_DENSE),
        )
        self.assertGreater(_watermarked_share(_open(dense.viewer)), _watermarked_share(_open(sparse.viewer)) * 2)

    def test_higher_opacity_marks_more_strongly(self):
        def strength(opacity):
            viewer = _open(render_proof_derivative(
                _jpeg((2400, 1600)), TEXT, _settings(watermark_opacity=opacity),
            ).viewer)
            diff = _difference(viewer)
            return sum(value * count for value, count in enumerate(diff.histogram()))

        self.assertGreater(strength(60), strength(10) * 2)

    def test_extra_text_lengthens_the_watermark(self):
        plain = render_proof_derivative(
            _jpeg((2400, 1600)), TEXT, _settings(watermark_placement=watermark.PLACEMENT_CORNER),
        )
        extra = render_proof_derivative(
            _jpeg((2400, 1600)), TEXT,
            _settings(watermark_placement=watermark.PLACEMENT_CORNER, watermark_extra_text='Studio Lumen'),
        )
        self.assertGreater(_watermarked_share(_open(extra.viewer)), _watermarked_share(_open(plain.viewer)))

    def test_exif_rotation_is_applied(self):
        buffer = BytesIO()
        exif = PILImage.Exif()
        exif[0x0112] = 6  # rotate 90° clockwise on display
        PILImage.new('RGB', (2400, 1600), (128, 128, 128)).save(buffer, format='JPEG', exif=exif)
        buffer.seek(0)
        result = render_proof_derivative(buffer, TEXT, _settings())
        self.assertEqual(result.size, (1067, 1600))
