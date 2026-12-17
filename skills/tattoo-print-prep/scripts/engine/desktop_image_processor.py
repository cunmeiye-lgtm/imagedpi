"""Composable image operations used by the desktop DPI tool."""

from __future__ import annotations

import os
import uuid
from dataclasses import dataclass
from math import isfinite
from pathlib import Path

from PIL import Image, ImageChops, ImageFilter
from PIL.TiffImagePlugin import IFDRational

from image_label import add_mirrored_code_band
from image_rotation import normalize_rotation
from manual_crop import CropBox, validate_crop_box


@dataclass(frozen=True)
class ProcessingOptions:
    adjust_dpi: bool = False
    add_code: bool = False
    remove_white: bool = False
    crop: bool = False

    @property
    def has_actions(self) -> bool:
        return self.adjust_dpi or self.remove_white or self.crop

    def validate(self) -> None:
        if self.add_code and not self.adjust_dpi:
            raise ValueError("增加编码前必须启用修改DPI")


@dataclass(frozen=True)
class DesktopProcessingResult:
    code_free_path: Path
    encoded_path: Path | None
    image_size_px: tuple[int, int]
    dpi: float | None
    width_mm: float | None
    height_mm: float | None
    layout: object | None = None


def output_name_for_source(
    source_path: str | os.PathLike[str],
    options: ProcessingOptions,
) -> str:
    source = Path(source_path)
    suffix = ".png" if options.remove_white else source.suffix
    return f"{source.stem}{suffix}"


def _remove_white_background(
    source: Image.Image,
    *,
    opaque_below: int = 235,
    transparent_at: int = 250,
) -> Image.Image:
    rgba = source.convert("RGBA")
    red, green, blue, original_alpha = rgba.split()
    whiteness = ImageChops.darker(ImageChops.darker(red, green), blue)
    span = transparent_at - opaque_below
    matte = whiteness.point(
        [
            255
            if value <= opaque_below
            else 0
            if value >= transparent_at
            else round(255 * (transparent_at - value) / span)
            for value in range(256)
        ]
    )
    alpha = ImageChops.multiply(original_alpha, matte)
    if alpha.getbbox() is None:
        raise ValueError("去除白色后没有可用图案")
    return Image.merge("RGBA", (red, green, blue, alpha))


def _has_alpha(image: Image.Image) -> bool:
    return image.mode in {"RGBA", "LA", "PA"} or "transparency" in image.info


def _content_mask(image: Image.Image) -> Image.Image:
    if _has_alpha(image):
        alpha = image.convert("RGBA").getchannel("A")
        if alpha.getextrema()[0] < 255:
            mask = alpha.point([0 if value < 24 else 255 for value in range(256)])
        else:
            alpha = None
    else:
        alpha = None
    if alpha is None:
        rgb = image.convert("RGB")
        red, green, blue = rgb.split()
        whiteness = ImageChops.darker(ImageChops.darker(red, green), blue)
        mask = whiteness.point([255 if value < 250 else 0 for value in range(256)])

    padded = Image.new("L", (mask.width + 2, mask.height + 2), 0)
    padded.paste(mask, (1, 1))
    neighbors = padded.filter(
        ImageFilter.Kernel(
            (3, 3),
            (1, 1, 1, 1, 0, 1, 1, 1, 1),
            scale=1,
        )
    ).crop((1, 1, mask.width + 1, mask.height + 1))
    return ImageChops.multiply(mask, neighbors)


def _crop_to_content(image: Image.Image) -> Image.Image:
    bounds = _content_mask(image).getbbox()
    if bounds is None:
        raise ValueError("裁剪后没有可用图案")
    return image.crop(bounds)


def _read_dpi(image: Image.Image) -> float | None:
    raw = image.info.get("dpi")
    try:
        value = float(raw[0] if isinstance(raw, (tuple, list)) else raw)
    except (TypeError, ValueError, IndexError):
        return None
    return value if 10 <= value <= 10_000 else None


def _source_resolution(image: Image.Image) -> tuple[float, float] | None:
    """Keep both original resolution axes for a crop without DPI adjustment."""
    horizontal = _read_dpi(image)
    if horizontal is None:
        return None
    raw = image.info.get("dpi")
    try:
        vertical = float(raw[1]) if isinstance(raw, (tuple, list)) else horizontal
    except (TypeError, ValueError, IndexError):
        vertical = horizontal
    if not 10 <= vertical <= 10_000:
        vertical = horizontal
    return horizontal, vertical


def _cropped_exif(exif: Image.Exif, size: tuple[int, int]) -> Image.Exif:
    updated = Image.Exif()
    if not len(exif):
        return updated
    updated.load(exif.tobytes())
    for width_tag, height_tag in ((256, 257), (40962, 40963)):
        if width_tag in updated:
            updated[width_tag] = size[0]
        if height_tag in updated:
            updated[height_tag] = size[1]
    if 34665 in updated:
        original_ifd = updated.get_ifd(34665)
        updated[34665] = {
            key: size[0] if key == 40962 else size[1] if key == 40963 else value
            for key, value in original_ifd.items()
        }
    return updated


def _density_pair(values, scale=1):
    if not isinstance(values, (tuple, list)) or len(values) != 2:
        return None
    try:
        if any(isinstance(value, bool) for value in values):
            return None
        pair = tuple(float(value) * scale for value in values)
        return pair if all(isfinite(value) and value > 0 for value in pair) else None
    except (TypeError, ValueError, ZeroDivisionError, OverflowError):
        return None


def _rotation_resolution(image, exif):
    if image.format in {"JPEG", "TIFF"}:
        unit = exif.get(296)
        density = _density_pair((exif.get(282), exif.get(283)), 2.54 if unit == 3 else 1)
        if density is not None and unit in (2, 3):
            return density
        if image.format == "JPEG" and image.info.get("jfif_unit") in (1, 2):
            scale = 2.54 if image.info["jfif_unit"] == 2 else 1
            return _density_pair(image.info.get("jfif_density"), scale)
        return None
    return _density_pair(image.info.get("dpi"))


def _rotation_metadata(image: Image.Image, degrees: float):
    """Read before TIFF loading removes orientation and changes resolution axes."""
    exif = Image.Exif()
    exif.load(image.getexif().tobytes())
    density = _rotation_resolution(image, exif)
    if density is not None:
        if image.format == "TIFF" and exif.get(274) in (5, 6, 7, 8):
            density = density[::-1]
        if abs(degrees) == 90:
            density = density[::-1]
    return density, exif


def _rotated_exif(exif, size, dpi, icc_profile):
    updated = _cropped_exif(exif, size)
    updated[274] = 1
    if dpi is not None:
        density = dpi if isinstance(dpi, tuple) else (dpi, dpi)
        updated[282], updated[283] = (IFDRational(value) for value in density)
        updated[296] = 2
    if 34675 in updated:
        if icc_profile:
            updated[34675] = icc_profile
        else:
            del updated[34675]
    return updated.tobytes()


def _icc_color_space(mode):
    if mode in {"1", "L", "LA", "La", "I", "F"} or mode.startswith("I;16"):
        return "GRAY"
    if mode in {"P", "PA", "RGB", "RGBA", "RGBa"}:
        return "RGB"
    return mode


def _save_image(
    image: Image.Image,
    path: Path,
    *,
    image_format: str,
    dpi: float | tuple[float, float] | None,
    icc_profile: bytes | None,
    exif: Image.Exif,
    preserve_metadata: bool = False,
    rotation_applied: bool = False,
    source_mode: str | None = None,
) -> None:
    options: dict[str, object] = {}
    if dpi is not None:
        options["dpi"] = dpi if isinstance(dpi, tuple) else (dpi, dpi)
    elif rotation_applied and image_format == "BMP":
        options["dpi"] = (0, 0)  # Pillow otherwise invents a 96-DPI physical size.
    if icc_profile and image_format != "BMP":
        options["icc_profile"] = icc_profile
    output = image
    if rotation_applied and image_format != "BMP":
        if source_mode and _icc_color_space(source_mode) != _icc_color_space(output.mode):
            icc_profile = None
        # Explicit None also prevents Pillow from reusing the source image.info profile.
        options["icc_profile"] = icc_profile
    if rotation_applied and image_format in {"JPEG", "PNG", "TIFF"}:
        options["exif"] = _rotated_exif(exif, output.size, dpi, icc_profile)
    elif image_format == "JPEG" or (image_format == "PNG" and preserve_metadata):
        updated_exif = _cropped_exif(exif, output.size) if preserve_metadata else Image.Exif()
        if not preserve_metadata:
            for key, value in exif.items():
                updated_exif[key] = value
        if dpi is not None and not isinstance(dpi, tuple):
            resolution = IFDRational(round(dpi * 100), 100)
            updated_exif[282] = resolution
            updated_exif[283] = resolution
            updated_exif[296] = 2
        if len(updated_exif):
            options["exif"] = updated_exif
    if image_format == "JPEG":
        if output.mode not in {"RGB", "CMYK", "L"}:
            output = output.convert("RGB")
        options.update({"quality": 95, "subsampling": 0, "optimize": True})
    elif image_format == "PNG":
        options.update({"compress_level": 1, "optimize": False})
    output.save(path, format=image_format, **options)


def _temporary_path(destination: Path) -> Path:
    return destination.parent / (
        f".{destination.stem}.{uuid.uuid4().hex}.tmp{destination.suffix}"
    )


def _publish_outputs(
    outputs: tuple[tuple[Path, Path], ...],
    *,
    overwrite: bool,
) -> None:
    if not overwrite:
        published: list[Path] = []
        try:
            for temporary, destination in outputs:
                os.rename(temporary, destination)
                published.append(destination)
        except Exception:
            for destination in published:
                destination.unlink(missing_ok=True)
            raise
        return

    backups: dict[Path, Path] = {}
    published: list[Path] = []
    try:
        for _, destination in outputs:
            if destination.exists():
                backup = _temporary_path(destination)
                os.replace(destination, backup)
                backups[destination] = backup
        for temporary, destination in outputs:
            os.replace(temporary, destination)
            published.append(destination)
    except Exception:
        for destination in published:
            destination.unlink(missing_ok=True)
        for destination, backup in backups.items():
            if backup.exists():
                os.replace(backup, destination)
        raise
    finally:
        for backup in backups.values():
            backup.unlink(missing_ok=True)


def process_desktop_image(
    source_path: str | os.PathLike[str],
    *,
    code_free_dir: str | os.PathLike[str],
    encoded_dir: str | os.PathLike[str] | None,
    code: str,
    options: ProcessingOptions,
    crop_box: CropBox | None = None,
    rotation_degrees: float = 0,
    target_long_edge_mm: float | None = None,
    overwrite: bool = True,
) -> DesktopProcessingResult:
    options.validate()
    rotation_degrees = normalize_rotation(rotation_degrees)
    if not options.has_actions and crop_box is None and not rotation_degrees:
        raise ValueError("请至少选择一个处理功能")
    if options.adjust_dpi and (target_long_edge_mm is None or target_long_edge_mm <= 0):
        raise ValueError("修改DPI需要有效的长边尺寸")
    if options.add_code and encoded_dir is None:
        raise ValueError("增加编码需要带编码输出目录")

    source_file = Path(source_path)
    output_root = Path(code_free_dir)
    output_name = output_name_for_source(source_file, options)
    output_file = output_root / output_name
    encoded_file = (
        Path(encoded_dir) / output_name
        if options.add_code and encoded_dir is not None
        else None
    )
    resolved_paths = {source_file.resolve(), output_file.resolve()}
    if encoded_file is not None:
        resolved_paths.add(encoded_file.resolve())
    expected_paths = 3 if encoded_file is not None else 2
    if len(resolved_paths) != expected_paths:
        raise ValueError("输出文件不能覆盖原图")
    if not overwrite and (
        output_file.exists() or (encoded_file is not None and encoded_file.exists())
    ):
        raise FileExistsError("输出文件已存在")

    with Image.open(source_file) as source:
        if rotation_degrees:
            from image_rotation import rotate_image, rotation_geometry

            rotation_geometry(source.size, rotation_degrees)
            source_resolution, exif = _rotation_metadata(source, rotation_degrees)
        source.load()
        source_format = str(source.format or "").upper()
        if not source_format:
            raise ValueError(f"无法识别图片格式：{source_file.name}")
        if rotation_degrees:
            source_dpi = source_resolution[0] if source_resolution is not None else None
        else:
            source_dpi = _read_dpi(source)
            source_resolution = _source_resolution(source)
            exif = source.getexif()
        icc_profile = source.info.get("icc_profile")
        source_mode = source.mode
        if rotation_degrees:
            rotated = rotate_image(source, rotation_degrees)
        else:
            rotated = source
        crop_box = validate_crop_box(crop_box, rotated.size)
        if not options.has_actions and crop_box is None and not rotation_degrees:
            raise ValueError("请至少选择一个处理功能")
        if crop_box is not None:
            output = rotated.crop(crop_box)
        else:
            output = rotated if rotation_degrees else source.copy()
        if options.remove_white:
            output = _remove_white_background(output)
        if options.crop:
            output = _crop_to_content(output)

    output_dpi = source_dpi
    width_mm = None
    height_mm = None
    labeled = None
    if options.adjust_dpi:
        long_px = max(output.size)
        output_dpi = round(long_px * 25.4 / float(target_long_edge_mm), 2)
        width_mm = round(output.width * 25.4 / output_dpi, 2)
        height_mm = round(output.height * 25.4 / output_dpi, 2)
    if options.add_code:
        labeled = add_mirrored_code_band(
            output,
            code,
            dpi=output_dpi,
            transparent_background=_has_alpha(output),
            placement="inside_auto",
            fallback_to_external=False,
        )
        if labeled.image.size != output.size:
            raise ValueError("编码不得扩大图案画布")

    output_file.parent.mkdir(parents=True, exist_ok=True)
    if encoded_file is not None:
        encoded_file.parent.mkdir(parents=True, exist_ok=True)
    temp = _temporary_path(output_file)
    encoded_temp = _temporary_path(encoded_file) if encoded_file is not None else None
    try:
        output_format = "PNG" if options.remove_white else source_format
        saved_dpi = (
            source_resolution
            if (crop_box is not None or rotation_degrees) and not options.adjust_dpi
            else output_dpi
        )
        _save_image(
            output,
            temp,
            image_format=output_format,
            dpi=saved_dpi,
            icc_profile=icc_profile,
            exif=exif,
            preserve_metadata=crop_box is not None,
            rotation_applied=bool(rotation_degrees),
            source_mode=source_mode,
        )
        if encoded_temp is not None and labeled is not None:
            _save_image(
                labeled.image,
                encoded_temp,
                image_format=output_format,
                dpi=saved_dpi,
                icc_profile=icc_profile,
                exif=exif,
                preserve_metadata=crop_box is not None,
                rotation_applied=bool(rotation_degrees),
                source_mode=source_mode,
            )
        with Image.open(temp) as verification:
            if verification.size != output.size:
                raise ValueError("无编码版尺寸验证失败")
            verification.verify()
        if encoded_temp is not None and labeled is not None:
            with Image.open(encoded_temp) as verification:
                if verification.size != labeled.image.size:
                    raise ValueError("带编码版尺寸验证失败")
                verification.verify()
        if not overwrite and (
            output_file.exists() or (encoded_file is not None and encoded_file.exists())
        ):
            raise FileExistsError("输出文件已存在")
        outputs = [(temp, output_file)]
        if encoded_temp is not None and encoded_file is not None:
            outputs.append((encoded_temp, encoded_file))
        _publish_outputs(tuple(outputs), overwrite=overwrite)
    finally:
        temp.unlink(missing_ok=True)
        if encoded_temp is not None:
            encoded_temp.unlink(missing_ok=True)

    return DesktopProcessingResult(
        code_free_path=output_file,
        encoded_path=encoded_file,
        image_size_px=output.size,
        dpi=output_dpi,
        width_mm=width_mm,
        height_mm=height_mm,
        layout=labeled.layout if labeled is not None else None,
    )
