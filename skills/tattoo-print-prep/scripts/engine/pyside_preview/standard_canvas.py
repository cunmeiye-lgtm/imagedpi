"""Render fixed transparent canvases from the accepted source edit only."""
from dataclasses import dataclass
from math import isfinite

from PIL import Image
from desktop_image_processor import _remove_white_background
from image_rotation import normalize_rotation, rotate_image, rotation_geometry
from manual_crop import validate_crop_box
from pyside_preview.source_dimensions import read_source_dimensions


def _positive(value, label):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value) or value <= 0:
        raise ValueError(f'{label}必须为有限正数')
    return value


@dataclass(frozen=True)
class CanvasSpec:
    width_px: int = 2000
    height_px: int = 2000
    dpi: float = 300.
    long_edge_cm: float | None = None
    remove_white: bool = False

    def __post_init__(self):
        if type(self.remove_white) is not bool:
            raise ValueError("去白设置必须为布尔值")
        if any(type(v) is not int or not 1 <= v <= 12000 for v in (self.width_px, self.height_px)):
            raise ValueError('画布宽高必须为 1～12000 的整数像素')
        if self.width_px * self.height_px > 40_000_000:
            raise ValueError('画布总像素不能超过4000万')
        if _positive(self.dpi, 'DPI') > 9600:
            raise ValueError('DPI 必须在 1～9600 之间')
        if self.dpi < 1:
            raise ValueError('DPI 必须在 1～9600 之间')
        if self.long_edge_cm is not None:
            _positive(self.long_edge_cm, '图案长边厘米')


@dataclass(frozen=True)
class CanvasGeometry:
    source_size: tuple[int, int]
    effective_size: tuple[int, int]
    artwork_size: tuple[int, int]
    position: tuple[int, int]
    width_mm: float
    height_mm: float
    scale_x: float
    scale_y: float


def source_fingerprint(path):
    stat = path.stat()
    return stat.st_size, stat.st_mtime_ns, stat.st_dev, stat.st_ino


def _source_edit(task):
    fingerprint = source_fingerprint(task.source)
    imported = getattr(task, 'source_fingerprint', None)
    if imported is not None and fingerprint[:2] != tuple(imported):
        raise ValueError('导入后原图发生变化，请重新导入')
    with Image.open(task.source) as source:
        dimensions = read_source_dimensions(source)
        source.load()
        if source.size != task.source_size:
            raise ValueError('原图像素与导入记录不符，请重新导入')
        angle = normalize_rotation(getattr(task, 'rotation_degrees', 0))
        rotated_size = rotation_geometry(source.size, angle).size
        crop = validate_crop_box(task.crop_box, rotated_size)
        image = rotate_image(source, angle).convert('RGBA')
        if crop is not None:
            image = image.crop(crop)
    if source_fingerprint(task.source) != fingerprint:
        raise ValueError('读取期间原图发生变化，请重试')
    return image, dimensions, angle


def _geometry(task, spec, size, dimensions, angle):
    if spec.long_edge_cm is not None:
        long_pixels = spec.long_edge_cm * 10 * spec.dpi / 25.4
        if not isfinite(long_pixels) or long_pixels > 2_147_483_647:
            raise ValueError("目标图案像素过大，请减小长边或 DPI")
        factor = max(1, int(long_pixels + .5)) / max(size)
        raw = tuple(value * factor for value in size)
    else:
        if dimensions is None:
            raise ValueError('原图缺少可信 DPI，请填写统一图案长边（厘米）')
        dx, dy = dimensions.dpi_x, dimensions.dpi_y
        if abs(angle) == 90:
            dx, dy = dy, dx
        elif angle not in (0, -180) and abs(dx-dy) > 0.01:
            raise ValueError('非直角旋转且原图 DPI 两轴不同，请填写统一图案长边（厘米）')
        raw = size[0] * spec.dpi / dx, size[1] * spec.dpi / dy
    if any(not isfinite(value) or value > 2_147_483_647 for value in raw):
        raise ValueError('目标图案像素过大，请减小长边或 DPI')
    artwork = tuple(max(1, int(value + .5)) for value in raw)
    if artwork[0] > spec.width_px or artwork[1] > spec.height_px:
        raise ValueError(f'图案需要 {artwork[0]} × {artwork[1]} 像素，超出当前画布；请增大画布或调整实际长边')
    position = ((spec.width_px-artwork[0])//2, (spec.height_px-artwork[1])//2)
    return CanvasGeometry(task.source_size, size, artwork, position,
                          raw[0]*25.4/spec.dpi, raw[1]*25.4/spec.dpi,
                          artwork[0]/size[0], artwork[1]/size[1])


def prepare_canvas_check(task, spec):
    """Validate the accepted edit and geometry without rendering an output canvas."""
    if not isinstance(spec, CanvasSpec):
        raise ValueError('画布参数无效')
    edited, dimensions, angle = _source_edit(task)
    try:
        geometry = _geometry(task, spec, edited.size, dimensions, angle)
        if spec.remove_white:
            prepared = _remove_white_background(edited)
            prepared.close()
        return geometry
    finally:
        edited.close()


def prepare_canvas(task, spec, maximum=None):
    """Return a complete canvas (or its thumbnail) and full-size geometry."""
    if not isinstance(spec, CanvasSpec):
        raise ValueError('画布参数无效')
    if maximum is not None and (not isinstance(maximum, tuple) or len(maximum) != 2 or
                               any(type(v) is not int or v <= 0 for v in maximum)):
        raise ValueError('预览尺寸必须是两个正整数')
    edited, dimensions, angle = _source_edit(task)
    geometry = _geometry(task, spec, edited.size, dimensions, angle)
    if spec.remove_white:
        prepared = _remove_white_background(edited)
    else:
        prepared = Image.new('RGBA', edited.size, 'white')
        prepared.alpha_composite(edited)
    artwork = prepared.resize(geometry.artwork_size, Image.Resampling.LANCZOS)
    canvas = Image.new('RGBA', (spec.width_px, spec.height_px), (0, 0, 0, 0))
    canvas.paste(artwork, geometry.position)
    canvas.info['dpi'] = (spec.dpi, spec.dpi)
    if maximum is not None:
        canvas.thumbnail(maximum, Image.Resampling.LANCZOS)
    return canvas, geometry
