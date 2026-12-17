"""Immutable clockwise image rotation shared by crop preview and processing."""

from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP, localcontext
import math

from PIL import Image


Matrix = tuple[float, float, float, float, float, float]


@dataclass(frozen=True)
class RotationGeometry:
    """Boundary-coordinate transforms, with the source centered in the output."""

    source_size: tuple[int, int]
    rotation_degrees: float
    size: tuple[int, int]
    forward_matrix: Matrix
    inverse_matrix: Matrix


def normalize_rotation(degrees) -> float:
    """Round to 0.1° clockwise and normalize to [-180, 180), with canonical zero."""
    if isinstance(degrees, bool) or not isinstance(degrees, (int, float)):
        raise ValueError("旋转角度必须为有限数值")
    try:
        if not math.isfinite(degrees):
            raise ValueError("旋转角度必须为有限数值")
        with localcontext() as context:
            context.prec = 400
            angle = (Decimal(str(degrees)) % 360).quantize(Decimal(".1"), rounding=ROUND_HALF_UP)
            if angle >= 180:
                angle -= 360
            elif angle < -180:
                angle += 360
        return 0. if angle == 0 else float(angle)
    except (OverflowError, ValueError) as error:
        raise ValueError("旋转角度必须为有限数值") from error


def _check_budget(size: tuple[int, int]) -> None:
    limit = Image.MAX_IMAGE_PIXELS
    if limit is not None and size[0] * size[1] > limit:
        raise ValueError("旋转后画布超过图像像素限制，请缩小图片后重试")
    if max(size) > 2_147_483_647:
        raise ValueError("旋转后画布超过图像尺寸限制，请缩小图片后重试")


def _inverse(matrix: Matrix) -> Matrix:
    a, b, c, d, e, f = matrix
    determinant = a * e - b * d
    return (e / determinant, -b / determinant, (b*f - e*c) / determinant,
            -d / determinant, a / determinant, (d*c - a*f) / determinant)


def rotation_geometry(source_size: tuple[int, int], degrees) -> RotationGeometry:
    """Match Pillow's expanded rotate geometry without allocating an image.

    Positive angles turn clockwise. Matrices map image boundary coordinates;
    ``forward_matrix`` is (a,b,c,d,e,f), x'=a*x+b*y+c, y'=d*x+e*y+f.
    """
    if (not isinstance(source_size, tuple) or len(source_size) != 2
            or any(type(value) is not int or value <= 0 for value in source_size)):
        raise ValueError("原图尺寸必须为两个正整数")
    angle = normalize_rotation(degrees)
    w, h = source_size
    if angle == 0:
        identity = (1., 0., 0., 0., 1., 0.)
        return RotationGeometry(source_size, angle, source_size, identity, identity)
    _check_budget(source_size)
    right_angles = {
        90.: ((h, w), (0., -1., float(h), 1., 0., 0.)),
        -90.: ((h, w), (0., 1., 0., -1., 0., float(w))),
        -180.: ((w, h), (-1., 0., float(w), 0., -1., float(h))),
    }
    if angle in right_angles:
        size, forward = right_angles[angle]
        return RotationGeometry(source_size, angle, size, forward, _inverse(forward))
    # Reproduce Pillow.rotate(-angle, expand=True), including 15-place trig
    # rounding and its centered expansion. The resulting matrix is inverse.
    radians = -math.radians((-angle) % 360.)
    a, b = round(math.cos(radians), 15), round(math.sin(radians), 15)
    d, e = -b, a
    c, f = a*(-w/2.) + b*(-h/2.) + w/2., d*(-w/2.) + e*(-h/2.) + h/2.
    corners = tuple((a*x + b*y + c, d*x + e*y + f)
                    for x, y in ((0, 0), (w, 0), (w, h), (0, h)))
    size = (math.ceil(max(x for x, _ in corners)) - math.floor(min(x for x, _ in corners)),
            math.ceil(max(y for _, y in corners)) - math.floor(min(y for _, y in corners)))
    _check_budget(size)
    tx, ty = -(size[0]-w)/2., -(size[1]-h)/2.
    inverse = (a, b, a*tx + b*ty + c, d, e, d*tx + e*ty + f)
    return RotationGeometry(source_size, angle, size, _inverse(inverse), inverse)


def rotate_image(image: Image.Image, degrees) -> Image.Image:
    """Return a clockwise, expanded copy; arbitrary angles use bicubic sampling.

    The alpha path interpolates premultiplied color, avoiding dark fringes.
    This function follows Pillow's decoded pixels and does not additionally
    transpose EXIF orientation. Metadata normalization belongs to the caller.
    """
    if not isinstance(image, Image.Image):
        raise ValueError("旋转需要有效图像")
    geometry = rotation_geometry(image.size, degrees)
    if geometry.rotation_degrees == 0:
        return image.copy()
    image.load()
    if image.size != geometry.source_size:
        geometry = rotation_geometry(image.size, geometry.rotation_degrees)
    transposes = {90.: Image.Transpose.ROTATE_270,
                  -90.: Image.Transpose.ROTATE_90,
                  -180.: Image.Transpose.ROTATE_180}
    if geometry.rotation_degrees in transposes:
        return image.transpose(transposes[geometry.rotation_degrees])
    # LAB's A channel is a color axis, not an opacity channel.
    has_alpha = (image.mode != "LAB" and any(band in ("A", "a") for band in image.getbands())
                 or "transparency" in image.info)
    if has_alpha:
        # Palette conversion applies tRNS to the input's internal palette.
        source = image.copy() if image.mode == "P" else image
        source = (source.convert("LA") if source.mode == "La" else source).convert("RGBA").convert("RGBa")
        result = source.transform(geometry.size, Image.Transform.AFFINE,
                                  geometry.inverse_matrix, Image.Resampling.BICUBIC,
                                  fillcolor=(0, 0, 0, 0))
        return result.convert("RGBA")
    source, fillcolor, target_mode = _opaque_source(image)
    result = source.transform(geometry.size, Image.Transform.AFFINE,
                              geometry.inverse_matrix, Image.Resampling.BICUBIC,
                              fillcolor=fillcolor)
    return result.convert(target_mode) if target_mode else result


def _opaque_source(image: Image.Image):
    # Pillow's 16-bit affine sampler processes bytes, not complete samples.
    # Signed 32-bit interpolation preserves unsigned 16-bit data; converting
    # back saturates bicubic overshoot, without reducing the source to 8 bits.
    if image.mode.startswith("I;16"):
        if image.mode not in ("I;16", "I;16L", "I;16B"):
            raise ValueError("此16位图像模式暂不支持任意角度旋转")
        return image.convert("I"), 65535, image.mode
    white = {"L": 255, "CMYK": (0, 0, 0, 0), "I": 255, "F": 255.,
             "RGB": (255, 255, 255), "RGBX": (255, 255, 255, 255),
             "LAB": (255, 128, 128), "HSV": (0, 0, 255),
             "YCbCr": (255, 128, 128)}
    if image.mode in white:
        return image, white[image.mode], None
    if image.mode == "1":
        return image.convert("L"), 255, None
    return image.convert("RGB"), (255, 255, 255), None
