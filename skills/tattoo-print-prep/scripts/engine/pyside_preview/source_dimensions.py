"""Read explicit physical resolution without inventing a default print size."""
from dataclasses import dataclass
from math import isfinite


@dataclass(frozen=True)
class SourceDimensions:
    width_mm: float
    height_mm: float
    dpi_x: float
    dpi_y: float


def _pair(values):
    if not isinstance(values, (tuple, list)) or len(values) != 2:
        return None
    try:
        if any(isinstance(value, bool) for value in values):
            return None
        numbers = tuple(float(value) for value in values)
        return numbers if all(isfinite(value) and value > 0 for value in numbers) else None
    except (TypeError, ValueError, ZeroDivisionError, OverflowError):
        return None


def _tag_resolution(tags):
    unit = tags.get(296)
    density = _pair((tags.get(282), tags.get(283)))
    if unit not in (2, 3) or density is None:
        return None
    return tuple(value * (2.54 if unit == 3 else 1) for value in density)


def _tiff_resolution(image):
    density = _tag_resolution(image.tag_v2)
    if density is None:
        return None
    orientation = image.tag_v2.get(274)
    if orientation in (5, 6, 7, 8):
        # Pillow exposes oriented pixel size on open, but leaves resolution raw.
        return density[1], density[0]
    if orientation is None and not image.tile and density[0] != density[1]:
        # Decoder removes orientation, even for square frames. Do not guess it.
        return None
    return density


def _resolution(image):
    image_format = str(image.format or '').upper()
    if image_format in ('PNG', 'BMP'):
        return _pair(image.info.get('dpi'))
    if image_format == 'TIFF':
        return _tiff_resolution(image)
    if image_format == 'JPEG':
        # Pillow's info.dpi prefers rounded JFIF and may synthesize 72 DPI.
        density = _tag_resolution(image.getexif())
        if density is not None:
            return density
        unit = image.info.get('jfif_unit')
        density = _pair(image.info.get('jfif_density'))
        if density is not None and unit in (1, 2):
            return tuple(value * (2.54 if unit == 2 else 1) for value in density)
    return None


def read_source_dimensions(image) -> SourceDimensions | None:
    """Read before load(): TIFF decoding can discard resolution-axis orientation."""
    try:
        density = _resolution(image)
        if density is None:
            return None
        dimensions = tuple(round(pixels * 25.4 / dpi, 2) for pixels, dpi in zip(image.size, density))
        if any(not isfinite(value) or value <= 0 for value in dimensions):
            return None
        return SourceDimensions(*dimensions, *density)
    except (AttributeError, KeyError, OSError, SyntaxError, TypeError, ValueError, ZeroDivisionError, OverflowError):
        return None
