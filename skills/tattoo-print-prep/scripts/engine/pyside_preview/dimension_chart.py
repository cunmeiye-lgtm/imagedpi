"""Fixed, local dimension-chart template; no cropping or source-file changes."""

from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP, localcontext
from functools import lru_cache
import math
import os
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from pyside_preview.dimension_chart_templates import template_label


@dataclass(frozen=True)
class ChartOptions:
    size: int = 1000
    template: str = "original"

    def __post_init__(self):
        if type(self.size) is not int or not 256 <= self.size <= 4096:
            raise ValueError("尺寸图边长须为256至4096之间的整数像素")
        template_label(self.template)


@dataclass(frozen=True)
class ChartLayout:
    card_box: tuple[int, int, int, int]
    width_axis: tuple[tuple[float, float], tuple[float, float]]
    height_axis: tuple[tuple[float, float], tuple[float, float]]
    width_label: str
    height_label: str
    image_box: tuple[int, int, int, int] | None = None


def dimension_chart_layout(pixel_size: tuple[int, int], width_mm: float, height_mm: float,
                           options: ChartOptions | None = None) -> ChartLayout:
    options = _options(options)
    if (not isinstance(pixel_size, tuple) or len(pixel_size) != 2
            or any(type(value) is not int or value <= 0 for value in pixel_size)):
        raise ValueError("尺寸图输入画布必须有有效的正整数像素尺寸")
    size = options.size
    dimensions = _millimetres(width_mm), _millimetres(height_mm)
    if options.template == "padded":
        width, height, image_width, image_height, dimensions = _padded_sizes(pixel_size, dimensions, size)
    else:
        # Keep the original template's rounding and raster geometry unchanged.
        factor = min(size * .775 / pixel_size[0], size * .82 / pixel_size[1])
        width, height = (max(1, round(value * factor)) for value in pixel_size)
        image_width, image_height = width, height
    left, top = round(size * .4675 - width / 2), round(size * .48 - height / 2)
    right, bottom = left + width, top + height
    image_left, image_top = left + (width - image_width) // 2, top + (height - image_height) // 2
    arrow_y, arrow_x = bottom + size * .03, right + size * .032
    return ChartLayout((left, top, right, bottom), ((left, arrow_y), (right, arrow_y)),
                       ((arrow_x, top), (arrow_x, bottom)),
                       *(_format_label(value) for value in dimensions),
                       (image_left, image_top, image_left + image_width, image_top + image_height))


def _padded_sizes(pixel_size, dimensions, size):
    # Virtual pixel extents encode 5mm per side using each source density. They
    # are never allocated, even for subnormal millimetres and enormous padding.
    with localcontext() as context:
        context.prec = 400
        expanded = tuple(value + 10 for value in dimensions)
        virtual = tuple(Decimal(pixels) * outer / inner
                        for pixels, outer, inner in zip(pixel_size, expanded, dimensions))
        factor = min(Decimal(size) * Decimal(".775") / virtual[0],
                     Decimal(size) * Decimal(".82") / virtual[1])
        width, height = (max(1, round(value * factor)) for value in virtual)
        image_width, image_height = (max(1, min(outer, round(Decimal(pixels) * factor)))
                                     for pixels, outer in zip(pixel_size, (width, height)))
    return width, height, image_width, image_height, expanded


def _options(options):
    if options is None:
        return ChartOptions()
    if not isinstance(options, ChartOptions):
        raise ValueError("尺寸图配置必须是ChartOptions")
    return options


def _millimetres(mm):
    if isinstance(mm, bool) or not isinstance(mm, (int, float)):
        raise ValueError("图案毫米尺寸必须为正的有限数值")
    try:
        if not math.isfinite(mm) or mm <= 0:
            raise ValueError("图案毫米尺寸必须为正的有限数值")
    except OverflowError as error:
        raise ValueError("图案毫米尺寸超出范围") from error
    return Decimal(str(mm))


def format_dimension_label(mm: float) -> str:
    """Use millimetres as source truth; never infer physical size from preview pixels."""
    return _format_label(_millimetres(mm))


def _format_label(value):
    with localcontext() as context:
        context.prec = 400  # Covers every finite IEEE-754 float, including huge values.
        cm = (value / 10).quantize(Decimal(".1"), rounding=ROUND_HALF_UP)
        inch = (value / Decimal("25.4")).quantize(Decimal(".1"), rounding=ROUND_HALF_UP)
    return f'{cm:.1f}cm/{inch:.1f}inch'


def render_dimension_chart(image: Image.Image, width_mm: float, height_mm: float,
                           options: ChartOptions | None = None) -> Image.Image:
    """Place the complete input canvas on a square RGB dimension-chart card."""
    if not isinstance(image, Image.Image):
        raise ValueError("尺寸图输入必须是PIL图像")
    size = _options(options).size
    layout = dimension_chart_layout(image.size, width_mm, height_mm, options)
    left, top, right, bottom = layout.card_box
    width, height = right - left, bottom - top
    result = Image.new("RGB", (size, size), (242, 243, 242))
    shadow = Image.new("RGBA", result.size)
    ImageDraw.Draw(shadow).rectangle((left - 1, top + 2, left + width + 1, top + height + 3),
                                    fill=(0, 0, 0, 35))
    shadow = shadow.filter(ImageFilter.GaussianBlur(max(1, size * .004)))
    result.paste(shadow, mask=shadow.getchannel("A"))
    card = Image.new("RGB", (width, height), "white")
    il, it, ir, ib = layout.image_box
    pixels = image.resize((ir - il, ib - it), Image.Resampling.LANCZOS).convert("RGBA")
    card.paste(pixels, (il - left, it - top), mask=pixels.getchannel("A"))
    result.paste(card, (left, top))
    draw = ImageDraw.Draw(result)
    _arrow(draw, *layout.width_axis, size / 1000)
    _arrow(draw, *layout.height_axis, size / 1000)
    arrow_y, arrow_x = layout.width_axis[0][1], layout.height_axis[0][0]
    width_text = _label_image(layout.width_label, size, size * .775)
    height_text = _label_image(layout.height_label, size, size * .82)
    height_text = height_text.transpose(Image.Transpose.ROTATE_270)
    result.paste(width_text, (round(left + width / 2 - width_text.width / 2),
                              round(arrow_y + size * .02)), width_text)
    result.paste(height_text, (round(arrow_x + size * .018),
                               round(top + height / 2 - height_text.height / 2)), height_text)
    return result


@lru_cache(maxsize=64)
def _font(size):
    candidates = (str(Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts/arial.ttf"),
                  "Arial.ttf", "DejaVuSans.ttf")
    for path in candidates:
        try:
            return ImageFont.truetype(path, size=size)
        except OSError:
            continue
    return ImageFont.load_default(size=size)


def _label_image(text, size, maximum_length):
    maximum_length = max(1, round(maximum_length))
    font = _font(max(1, round(size * .032)))
    low, high = 1, max(1, round(size * .032))
    while low <= high:
        middle = (low + high) // 2
        candidate = _font(middle)
        box = candidate.getbbox(text)
        if box[2] - box[0] <= maximum_length:
            font, low = candidate, middle + 1
        else:
            high = middle - 1
    box = font.getbbox(text)
    label = Image.new("RGBA", (max(1, box[2] - box[0]), max(1, box[3] - box[1])))
    ImageDraw.Draw(label).text((-box[0], -box[1]), text, fill=(15, 17, 15, 255), font=font)
    if label.width > maximum_length:
        label.thumbnail((maximum_length, max(1, round(size * .04))), Image.Resampling.LANCZOS)
    return label


def _arrow(draw, first, last, scale):
    dx, dy = last[0] - first[0], last[1] - first[1]
    length = (dx * dx + dy * dy) ** .5
    ux, uy = dx / length, dy / length
    head, half = min(18 * scale, length / 3), min(6 * scale, length / 6)
    color = (70, 74, 71)
    draw.line((first, last), fill=color, width=max(1, round(3 * scale)))
    for point, direction in ((first, 1), (last, -1)):
        x, y = point
        base = x + direction * head * ux, y + direction * head * uy
        draw.polygon((point, (base[0] - half * uy, base[1] + half * ux),
                      (base[0] + half * uy, base[1] - half * ux)), fill=color)
