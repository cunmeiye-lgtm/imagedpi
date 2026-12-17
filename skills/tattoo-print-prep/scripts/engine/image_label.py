# -*- coding: utf-8 -*-
"""Create printable white code bands without mutating source images."""

from __future__ import annotations

import os
import uuid
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFont, ImageOps
from PIL.TiffImagePlugin import IFDRational


LABEL_GAP_MM = 5.0
LABEL_TEXT_HEIGHT_MM = 2.0
LABEL_BOTTOM_PADDING_MM = 0.0
LABEL_HORIZONTAL_MARGIN_MM = 5.0
LABEL_INSIDE_CLEARANCE_MM = 1.0
LABEL_MIN_TEXT_HEIGHT_MM = 2.0
LABEL_TEXT_HEIGHT_STEP_MM = 0.5
LABEL_SCAN_STEP_MM = 0.5


class CodePlacementError(ValueError):
    """No safe in-canvas position can hold the mirrored code."""


@dataclass(frozen=True)
class LabelLayout:
    gap_px: int
    text_area_px: int
    bottom_padding_px: int
    band_height_px: int
    total_height_mm: float
    code_bbox: tuple[int, int, int, int] | None
    placement: str = "external_bottom"
    text_height_mm: float = LABEL_TEXT_HEIGHT_MM
    clearance_px: int = 0
    rotation_degrees: int = 0


@dataclass(frozen=True)
class LabeledImageResult:
    image: Image.Image
    layout: LabelLayout


def millimeters_to_pixels(value_mm: float, dpi: float) -> int:
    if value_mm < 0:
        raise ValueError("毫米值不能为负数")
    if dpi <= 0:
        raise ValueError("DPI 必须大于 0")
    return max(0, round(value_mm * dpi / 25.4))


def _font_candidates() -> tuple[Path, ...]:
    windows_dir = Path(os.environ.get("WINDIR", r"C:\Windows"))
    return (
        windows_dir / "Fonts" / "arialbd.ttf",
        windows_dir / "Fonts" / "seguisb.ttf",
    )


def _load_bold_font(size_px: int) -> ImageFont.FreeTypeFont:
    for candidate in _font_candidates():
        if candidate.is_file():
            return ImageFont.truetype(str(candidate), size=size_px)
    return ImageFont.load_default(size=size_px)


def _measure_text(
    code: str,
    font: ImageFont.ImageFont,
) -> tuple[tuple[int, int, int, int], int, int]:
    draw = ImageDraw.Draw(Image.new("L", (1, 1)))
    bbox = draw.textbbox((0, 0), code, font=font)
    return bbox, bbox[2] - bbox[0], bbox[3] - bbox[1]


def _fit_font(
    code: str,
    target_height_px: int,
    max_width_px: int,
) -> tuple[ImageFont.ImageFont, tuple[int, int, int, int]]:
    low = 1
    high = max(4, target_height_px * 4)
    best_font = _load_bold_font(1)
    best_bbox, _, _ = _measure_text(code, best_font)
    while low <= high:
        size = (low + high) // 2
        font = _load_bold_font(size)
        bbox, width, height = _measure_text(code, font)
        if width <= max_width_px and height <= target_height_px:
            best_font = font
            best_bbox = bbox
            low = size + 1
        else:
            high = size - 1
    return best_font, best_bbox


def _normalize_source(
    source: Image.Image,
    *,
    transparent_background: bool,
) -> Image.Image:
    if (
        transparent_background
        or "A" in source.getbands()
        or source.info.get("transparency") is not None
    ):
        return source.convert("RGBA")
    if source.mode in {"RGB", "CMYK", "L"}:
        return source.copy()
    return source.convert("RGB")


def _background_for_mode(mode: str) -> int | tuple[int, ...]:
    return {
        "RGBA": (0, 0, 0, 0),
        "RGB": (255, 255, 255),
        "CMYK": (0, 0, 0, 0),
        "L": 255,
    }[mode]


def _black_for_mode(mode: str) -> int | tuple[int, ...]:
    return {
        "RGBA": (0, 0, 0, 255),
        "RGB": (0, 0, 0),
        "CMYK": (0, 0, 0, 255),
        "L": 0,
    }[mode]


def _visibility_mask(source: Image.Image) -> Image.Image:
    if "A" in source.getbands():
        alpha = source.getchannel("A")
        if alpha.getextrema() != (255, 255):
            return alpha.point([0 if value < 24 else 255 for value in range(256)])
    red, green, blue = source.convert("RGB").split()
    whiteness = ImageChops.darker(ImageChops.darker(red, green), blue)
    return whiteness.point([255 if value < 248 else 0 for value in range(256)])


def _block_enclosed_empty_regions(occupied: Image.Image) -> Image.Image:
    """Treat transparent/white holes enclosed by artwork as occupied content."""
    padded = Image.new("L", (occupied.width + 2, occupied.height + 2), 0)
    padded.paste(occupied, (1, 1))
    ImageDraw.floodfill(padded, (0, 0), 128, border=255)
    exterior = padded.crop((1, 1, occupied.width + 1, occupied.height + 1))
    return exterior.point([255 if value != 128 else 0 for value in range(256)])


def _text_mask(
    code: str,
    *,
    target_height_px: int,
    max_width_px: int,
    mirrored: bool,
) -> Image.Image:
    font, bbox = _fit_font(code, target_height_px, max_width_px)
    width = max(1, bbox[2] - bbox[0])
    height = max(1, bbox[3] - bbox[1])
    mask = Image.new("L", (width, height), 0)
    ImageDraw.Draw(mask).text(
        (-bbox[0], -bbox[1]),
        code,
        font=font,
        fill=255,
    )
    return ImageOps.mirror(mask) if mirrored else mask


def _zero_runs(columns: list[int] | tuple[int, ...]) -> tuple[tuple[int, int], ...]:
    runs: list[tuple[int, int]] = []
    start: int | None = None
    for index, occupied in enumerate((*columns, 1)):
        if not occupied and start is None:
            start = index
        elif occupied and start is not None:
            runs.append((start, index))
            start = None
    return tuple(runs)


def _has_direct_edge_corridor(
    occupied: Image.Image,
    *,
    zone_x: int,
    zone_y: int,
    zone_width: int,
    zone_height: int,
) -> bool:
    right = zone_x + zone_width
    bottom = zone_y + zone_height
    corridors = (
        (zone_x, 0, right, zone_y),
        (zone_x, bottom, right, occupied.height),
        (0, zone_y, zone_x, bottom),
        (right, zone_y, occupied.width, bottom),
    )
    return any(
        left >= corridor_right
        or top >= corridor_bottom
        or occupied.crop((left, top, corridor_right, corridor_bottom)).getbbox()
        is None
        for left, top, corridor_right, corridor_bottom in corridors
    )


def _find_inside_position(
    occupied: Image.Image,
    *,
    text_size: tuple[int, int],
    clearance_px: int,
    scan_step_px: int,
) -> tuple[int, int] | None:
    text_width, text_height = text_size
    zone_width = text_width + 2 * clearance_px
    zone_height = text_height + 2 * clearance_px
    if zone_width > occupied.width or zone_height > occupied.height:
        return None

    max_y = occupied.height - zone_height
    y_positions = list(range(max_y, -1, -scan_step_px))
    if not y_positions or y_positions[-1] != 0:
        y_positions.append(0)
    desired_x = (occupied.width - zone_width) // 2
    for zone_y in y_positions:
        columns, _ = occupied.crop(
            (0, zone_y, occupied.width, zone_y + zone_height)
        ).getprojection()
        candidates: list[int] = []
        for run_start, run_end in _zero_runs(columns):
            if run_end - run_start < zone_width:
                continue
            nearest = min(max(desired_x, run_start), run_end - zone_width)
            zone_x_options = sorted(
                {run_start, nearest, run_end - zone_width},
                key=lambda value: abs(value - desired_x),
            )
            candidates.extend(
                zone_x
                for zone_x in zone_x_options
                if _has_direct_edge_corridor(
                    occupied,
                    zone_x=zone_x,
                    zone_y=zone_y,
                    zone_width=zone_width,
                    zone_height=zone_height,
                )
            )
        if candidates:
            zone_x = min(candidates, key=lambda value: abs(value - desired_x))
            return zone_x + clearance_px, zone_y + clearance_px
    return None


def _add_inside_code(
    source: Image.Image,
    code: str,
    *,
    dpi: float,
    mirrored: bool,
) -> LabeledImageResult:
    clearance_px = millimeters_to_pixels(LABEL_INSIDE_CLEARANCE_MM, dpi)
    scan_step_px = max(1, millimeters_to_pixels(LABEL_SCAN_STEP_MM, dpi))
    occupied = _block_enclosed_empty_regions(_visibility_mask(source))
    maximum_width = max(1, source.width - 2 * clearance_px)
    maximum_height = max(1, source.height - 2 * clearance_px)
    height_mm = LABEL_TEXT_HEIGHT_MM
    while height_mm >= LABEL_MIN_TEXT_HEIGHT_MM - 1e-9:
        target_height_px = millimeters_to_pixels(height_mm, dpi)
        for rotation_degrees, max_length_px in (
            (0, maximum_width),
            (90, maximum_height),
        ):
            base_mask = _text_mask(
                code,
                target_height_px=target_height_px,
                max_width_px=max_length_px,
                mirrored=mirrored,
            )
            mask = (
                base_mask
                if rotation_degrees == 0
                else base_mask.transpose(Image.Transpose.ROTATE_270)
            )
            position = _find_inside_position(
                occupied,
                text_size=mask.size,
                clearance_px=clearance_px,
                scan_step_px=scan_step_px,
            )
            if position is None:
                continue
            output = source.copy()
            output.paste(
                Image.new(output.mode, mask.size, _black_for_mode(output.mode)),
                position,
                mask,
            )
            code_bbox = (
                position[0],
                position[1],
                position[0] + mask.width,
                position[1] + mask.height,
            )
            layout = LabelLayout(
                gap_px=clearance_px,
                text_area_px=target_height_px,
                bottom_padding_px=0,
                band_height_px=0,
                total_height_mm=round(source.height * 25.4 / dpi, 2),
                code_bbox=code_bbox,
                placement="inside_auto",
                text_height_mm=round(base_mask.height * 25.4 / dpi, 2),
                clearance_px=clearance_px,
                rotation_degrees=rotation_degrees,
            )
            return LabeledImageResult(output, layout)
        height_mm -= LABEL_TEXT_HEIGHT_STEP_MM
    raise CodePlacementError("现有画布内没有可安全放置编码的透明或空白区域")


def add_code_band(
    source: Image.Image,
    code: str,
    *,
    dpi: float,
    mirrored: bool = True,
    transparent_background: bool = False,
    placement: str = "external_bottom",
    fallback_to_external: bool = True,
) -> LabeledImageResult:
    """Return a new image with a physically sized printable code band."""
    normalized_code = str(code).strip()
    if not normalized_code:
        raise ValueError("图案编码不能为空")

    gap_px = millimeters_to_pixels(LABEL_GAP_MM, dpi)
    text_area_px = millimeters_to_pixels(LABEL_TEXT_HEIGHT_MM, dpi)
    bottom_padding_px = millimeters_to_pixels(LABEL_BOTTOM_PADDING_MM, dpi)
    margin_px = millimeters_to_pixels(LABEL_HORIZONTAL_MARGIN_MM, dpi)
    band_height_px = gap_px + text_area_px + bottom_padding_px

    normalized_source = _normalize_source(
        source,
        transparent_background=transparent_background,
    )
    resolved_placement = placement
    if placement == "inside_auto":
        try:
            return _add_inside_code(
                normalized_source,
                normalized_code,
                dpi=dpi,
                mirrored=mirrored,
            )
        except CodePlacementError:
            if not fallback_to_external:
                raise
            resolved_placement = "external_bottom_fallback"
    if resolved_placement not in {"external_bottom", "external_bottom_fallback"}:
        raise ValueError(f"不支持的编码位置模式：{placement}")
    output = Image.new(
        normalized_source.mode,
        (source.width, source.height + band_height_px),
        _background_for_mode(normalized_source.mode),
    )
    output.paste(normalized_source, (0, 0))

    max_width_px = max(1, source.width - 2 * margin_px)
    font, text_bbox = _fit_font(
        normalized_code,
        max(1, text_area_px),
        max_width_px,
    )
    text_width = text_bbox[2] - text_bbox[0]
    text_x = (source.width - text_width) // 2 - text_bbox[0]
    text_y = gap_px - text_bbox[1]

    band_mask = Image.new("L", (source.width, band_height_px), 0)
    ImageDraw.Draw(band_mask).text(
        (text_x, text_y),
        normalized_code,
        font=font,
        fill=255,
    )
    if mirrored:
        band_mask = ImageOps.mirror(band_mask)
    mask_bbox = band_mask.getbbox()
    output.paste(
        Image.new(output.mode, band_mask.size, _black_for_mode(output.mode)),
        (0, source.height),
        band_mask,
    )
    code_bbox = None
    if mask_bbox:
        code_bbox = (
            mask_bbox[0],
            source.height + mask_bbox[1],
            mask_bbox[2],
            source.height + mask_bbox[3],
        )

    layout = LabelLayout(
        gap_px=gap_px,
        text_area_px=text_area_px,
        bottom_padding_px=bottom_padding_px,
        band_height_px=band_height_px,
        total_height_mm=round(output.height * 25.4 / dpi, 2),
        code_bbox=code_bbox,
        placement=resolved_placement,
        text_height_mm=round(
            (mask_bbox[3] - mask_bbox[1]) * 25.4 / dpi,
            2,
        ) if mask_bbox else 0.0,
    )
    return LabeledImageResult(output, layout)


def add_mirrored_code_band(
    source: Image.Image,
    code: str,
    *,
    dpi: float,
    transparent_background: bool = False,
    placement: str = "external_bottom",
    fallback_to_external: bool = True,
) -> LabeledImageResult:
    return add_code_band(
        source,
        code,
        dpi=dpi,
        mirrored=True,
        transparent_background=transparent_background,
        placement=placement,
        fallback_to_external=fallback_to_external,
    )


def save_labeled_image(
    source_path: str | os.PathLike[str],
    output_path: str | os.PathLike[str],
    *,
    code: str,
    dpi: float,
    placement: str = "inside_auto",
    fallback_to_external: bool = True,
) -> LabelLayout:
    """Render and save a mirrored code while preserving useful metadata."""
    source_file = Path(source_path)
    output_file = Path(output_path)
    if source_file.resolve() == output_file.resolve():
        raise ValueError("输出文件不能覆盖原图")

    with Image.open(source_file) as source:
        source.load()
        image_format = str(source.format or "").upper()
        if not image_format:
            raise ValueError(f"无法识别图片格式：{source_file.name}")
        icc_profile = source.info.get("icc_profile")
        exif = source.getexif()
        result = add_mirrored_code_band(
            source,
            code,
            dpi=dpi,
            transparent_background=image_format in {"PNG", "TIFF"},
            placement=placement,
            fallback_to_external=fallback_to_external,
        )

    save_options: dict[str, object] = {"dpi": (dpi, dpi)}
    if icc_profile:
        save_options["icc_profile"] = icc_profile
    if image_format == "PNG":
        save_options.update({"compress_level": 1, "optimize": False})

    output_image = result.image
    if image_format == "JPEG":
        if output_image.mode not in {"RGB", "CMYK", "L"}:
            output_image = output_image.convert("RGB")
        save_options.update(
            {
                "quality": 95,
                "subsampling": 0,
                "optimize": True,
            }
        )
        resolution = IFDRational(round(dpi * 100), 100)
        exif[282] = resolution
        exif[283] = resolution
        exif[296] = 2
        save_options["exif"] = exif

    output_image.save(output_file, format=image_format, **save_options)
    return result.layout


def _save_pair_member(
    image: Image.Image,
    path: Path,
    *,
    image_format: str,
    dpi: float,
    icc_profile: bytes | None,
    exif: Image.Exif,
) -> None:
    options: dict[str, object] = {"dpi": (dpi, dpi)}
    if icc_profile:
        options["icc_profile"] = icc_profile
    output = image
    if image_format == "JPEG":
        if output.mode not in {"RGB", "CMYK", "L"}:
            output = output.convert("RGB")
        resolution = IFDRational(round(dpi * 100), 100)
        updated_exif = Image.Exif()
        for key, value in exif.items():
            updated_exif[key] = value
        updated_exif[282] = resolution
        updated_exif[283] = resolution
        updated_exif[296] = 2
        options.update(
            {
                "quality": 95,
                "subsampling": 0,
                "optimize": True,
                "exif": updated_exif,
            }
        )
    output.save(path, format=image_format, **options)


def save_image_pair(
    source_path: str | os.PathLike[str],
    encoded_path: str | os.PathLike[str],
    code_free_path: str | os.PathLike[str],
    *,
    code: str,
    dpi: float,
    overwrite: bool,
) -> LabelLayout:
    """Validate two temporary outputs, then publish code-free and encoded copies."""
    source_file = Path(source_path)
    encoded_file = Path(encoded_path)
    code_free_file = Path(code_free_path)
    resolved = {
        source_file.resolve(),
        encoded_file.resolve(),
        code_free_file.resolve(),
    }
    if len(resolved) != 3:
        raise ValueError("源文件、带编码目录和无编码目录必须互不相同")
    if not overwrite and (encoded_file.exists() or code_free_file.exists()):
        raise FileExistsError("输出文件已存在")

    with Image.open(source_file) as source:
        source.load()
        image_format = str(source.format or "").upper()
        if not image_format:
            raise ValueError(f"无法识别图片格式：{source_file.name}")
        icc_profile = source.info.get("icc_profile")
        exif = source.getexif()
        code_free = source.copy()
        labeled = add_mirrored_code_band(
            source,
            code,
            dpi=dpi,
            transparent_background=image_format in {"PNG", "TIFF"},
            placement="inside_auto",
        )

    encoded_file.parent.mkdir(parents=True, exist_ok=True)
    code_free_file.parent.mkdir(parents=True, exist_ok=True)
    encoded_temp = encoded_file.parent / (
        f".{encoded_file.stem}.{uuid.uuid4().hex}.tmp{encoded_file.suffix}"
    )
    code_free_temp = code_free_file.parent / (
        f".{code_free_file.stem}.{uuid.uuid4().hex}.tmp{code_free_file.suffix}"
    )
    try:
        _save_pair_member(
            code_free,
            code_free_temp,
            image_format=image_format,
            dpi=dpi,
            icc_profile=icc_profile,
            exif=exif,
        )
        _save_pair_member(
            labeled.image,
            encoded_temp,
            image_format=image_format,
            dpi=dpi,
            icc_profile=icc_profile,
            exif=exif,
        )
        with Image.open(code_free_temp) as verification:
            if verification.size != code_free.size:
                raise ValueError("无编码版尺寸验证失败")
            verification.verify()
        with Image.open(encoded_temp) as verification:
            if verification.size != labeled.image.size:
                raise ValueError("带编码版尺寸验证失败")
            verification.verify()
        if not overwrite and (encoded_file.exists() or code_free_file.exists()):
            raise FileExistsError("输出文件已存在")
        replace = os.replace if overwrite else os.rename
        replace(code_free_temp, code_free_file)
        replace(encoded_temp, encoded_file)
    finally:
        code_free_temp.unlink(missing_ok=True)
        encoded_temp.unlink(missing_ok=True)
    return labeled.layout


def create_labeled_version(
    code_free_path: str | os.PathLike[str],
    destination_root: str | os.PathLike[str],
    *,
    code: str,
) -> Path:
    """Atomically publish a missing labeled counterpart using the source DPI."""
    source = Path(code_free_path)
    target = Path(destination_root) / source.name
    if target.exists():
        return target
    try:
        with Image.open(source) as image:
            raw_dpi = image.info.get("dpi")
            dpi = float(raw_dpi[0] if isinstance(raw_dpi, (tuple, list)) else raw_dpi)
    except (OSError, TypeError, ValueError, IndexError) as exc:
        raise ValueError("无编码成品缺少有效DPI，无法安全补齐带编码版") from exc
    if not 10 <= dpi <= 10_000:
        raise ValueError("无编码成品缺少有效DPI，无法安全补齐带编码版")

    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.parent / f".{target.stem}.{uuid.uuid4().hex}.tmp{target.suffix}"
    try:
        save_labeled_image(source, temp, code=code, dpi=dpi)
        with Image.open(temp) as verification:
            verification.verify()
        if target.exists():
            return target
        os.rename(temp, target)
    finally:
        temp.unlink(missing_ok=True)
    return target
