"""Local tattoo print production entry point. Use -I -B -X utf8."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import shutil
import sys
import tempfile
import uuid
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

from PIL import Image, ImageChops
from openpyxl import load_workbook

HERE = Path(__file__).resolve().parent
ENGINE = HERE / "engine"
if not ENGINE.is_dir():
    sys.exit("缺少 scripts/engine，请安装完整的技能目录")
sys.path.insert(0, str(ENGINE))
from desktop_image_processor import _remove_white_background, _crop_to_content
from image_label import add_mirrored_code_band
from pyside_preview.chart_output_paths import chart_destination, reserved_name
from pyside_preview.dimension_chart import ChartOptions, render_dimension_chart, dimension_chart_layout
from pyside_preview.source_dimensions import read_source_dimensions, SourceDimensions
from pyside_preview.standard_canvas import CanvasSpec, _geometry

KINDS = ("free", "code", "original", "padded", "canvas")
DEFAULT_BOOK = Path("O:/尺寸-资料-上架.xlsx")
DEFAULT_ROOT = Path("V:/")
EXTENSIONS = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".webp", ".bmp"}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def arguments(argv):
    p = argparse.ArgumentParser(allow_abbrev=False, description="制图预检，指定 --apply 才写入。")
    p.add_argument("source", type=Path, help="单张图或目录（递归）")
    p.add_argument("--series", help="按数字前的批次筛选，如 YY")
    p.add_argument("--book", type=Path, default=DEFAULT_BOOK)
    p.add_argument("--sheet", help="仅使用指定工作表")
    p.add_argument("--root", type=Path, default=DEFAULT_ROOT, help="替代 V 盘的输出根目录")
    p.add_argument("--canvas-dir", type=Path, help="产品图的确切输出目录")
    p.add_argument("--only", nargs="+", choices=KINDS)
    p.add_argument("--ready", action="store_true", help="使用已有无编码透明 PNG 的真实 DPI")
    p.add_argument("--recursive", action="store_true", help="已有无编码图也扫描子目录")
    p.add_argument("--long-cm", type=float, help="明确指定统一长边厘米，跳过表格")
    p.add_argument("--canvas-size", type=int, default=4000)
    p.add_argument("--canvas-dpi", type=float, default=300)
    p.add_argument("--apply", action="store_true")
    a = p.parse_args(argv)
    if a.ready:
        require(a.only and "free" not in a.only and a.long_cm is None,
                "已有无编码版请以 --only 指定派生版本，不重设尺寸或导出 free")
    if a.series is not None:
        require(re.fullmatch(r"[A-Za-z]+(?:-[A-Za-z]+)*", a.series), "批次字母不合法")
    if a.long_cm is not None:
        require(math.isfinite(a.long_cm) and a.long_cm > 0, "长边须为正数")
    require(a.source.exists(), f"找不到输入 {a.source}")
    return a


def group(code):
    match = re.search(r"(?:^|_)([A-Za-z]+(?:-[A-Za-z]+)*)\d+$", code)
    return match[1].upper() if match else None


def inputs(a):
    base = a.source.resolve()
    pattern = "**/*" if not a.ready or a.recursive else "*"
    candidates = [base] if base.is_file() else base.glob(pattern)
    found = {}
    for f in candidates:
        if f.suffix.lower() not in EXTENSIONS:
            continue
        if "拆分单图" in f.parts or f.stem.endswith(("_尺寸图", "_尺寸图_加1cm")):
            continue
        if a.series and group(f.stem) != a.series.upper():
            continue
        if not f.is_file():
            continue
        require(f.resolve().is_relative_to(base), f"源路径越界 {f}")
        require(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", f.stem)
                and not reserved_name(f.name), f"请核对未编码的文件 {f}")
        key = f.stem.casefold()
        require(key not in found, f"重复编码 {f} / {found.get(key)}")
        found[key] = f
    require(found, "没有匹配的图片，请检查目录、批次和排除项")
    return tuple(found[k] for k in sorted(found))


def sizes(a, files):
    if a.ready or a.long_cm is not None:
        return {}
    keys = {f.stem[4:5].upper() for f in files}
    require(all(re.fullmatch("[A-Z]", key) for key in keys), "第 5 位缺少尺寸字母，请核对文件名或指定 --long-cm")
    table = load_workbook(a.book, read_only=True, data_only=True, keep_links=False)
    values = {}
    try:
        sheets = [table[a.sheet]] if a.sheet else table.worksheets
        for sheet in sheets:
            for i, row in enumerate(sheet.iter_rows(max_col=7, values_only=True), 1):
                key = str(row[1]).strip().upper()
                if key not in keys:
                    continue
                where = f"{sheet.title} 第 {i} 行 {key}"
                require(all(type(v) in (int, float) and math.isfinite(v) and v > 0
                            for v in row[5:7]), f"{where} 的 F/G 须有正数，请检查公式缓存")
                length = max(row[5:7]) * 10
                require(key not in values or values[key] == length,
                        f"{where} 的长边与其他记录冲突，请指定 --sheet 或修正数据")
                values[key] = length
    finally:
        table.close()
    require(keys <= values.keys(), f"B 列缺少尺寸码 {sorted(keys-values.keys())}")
    return values


def destination(a, f, kind):
    if kind in ("free", "code"):
        return a.root / ("无编码版" if kind == "free" else "排版图片_2mm编码版") / (f.stem+".png")
    if kind in ("original", "padded"):
        sub = "图案尺寸" if kind == "original" else "纸张尺寸"
        return chart_destination(a.root/"尺寸图"/sub, f.name, kind, group_by_prefix=True)
    if a.canvas_dir:
        return a.canvas_dir / (f.stem+".png")
    folder = group(f.stem)
    require(folder and not reserved_name(folder),
            f"{f.name} 无法确定产品目录，请指定 --canvas-dir")
    return a.root/"1.产品图"/folder/(f.stem+".png")


def checked_path(a, path, kind):
    root = (a.canvas_dir if kind == "canvas" and a.canvas_dir else a.root).resolve()
    resolved = path.resolve()
    require(resolved.is_relative_to(root) and not path.is_symlink(), f"输出路径异常 {path}")
    require(not resolved.is_relative_to(a.source.resolve()), f"输出与输入重叠 {path}")
    for parent in resolved.parents:
        if parent.exists():
            require(parent.is_dir(), f"输出路径被文件占用 {parent}")
            break
    else:
        raise ValueError(f"输出盘不可用 {path}")
    require(not resolved.exists() or resolved.is_file(), f"目标不是文件 {path}")
    return resolved


@dataclass(frozen=True)
class Artwork:
    image: Image.Image
    dpi: float
    mm: tuple[float, float]


def load_art(a, f, values):
    with Image.open(f) as im:
        require(im.width * im.height <= 40_000_000, "单图像素超过 4000 万")
        require(getattr(im, "n_frames", 1) == 1 and im.getexif().get(274, 1) == 1,
                "请先确认多帧图片或 EXIF 方向")
        if a.ready:
            physical = read_source_dimensions(im)
            require(im.format == "PNG" and im.mode == "RGBA" and physical
                    and 1 <= physical.dpi_x <= 25000 and abs(physical.dpi_x - physical.dpi_y) < .01
                    and im.getchannel("A").getextrema()[0] == 0 and im.getbbox(),
                    "无编码版必须是含透明背景、有效图案和等轴 DPI 的 PNG")
            return Artwork(im.copy(), physical.dpi_x, tuple(n*25.4/physical.dpi_x for n in im.size))
        art = _crop_to_content(_remove_white_background(im))
    length = 10*a.long_cm if a.long_cm is not None else values[f.stem[4].upper()]
    dpi = round(max(art.size)*25.4/length, 2)
    require(dpi >= 1 and dpi <= 25000, f"图案 DPI 异常 {dpi}")
    return Artwork(art, dpi, tuple(n*length/max(art.size) for n in art.size))


def canvas_geometry(a, art):
    spec = CanvasSpec(a.canvas_size, a.canvas_size, a.canvas_dpi)
    density = round(art.dpi/.0254)*.0254
    dimensions = SourceDimensions(*art.mm, density, density)
    task = SimpleNamespace(source_size=art.image.size)
    return _geometry(task, spec, art.image.size, dimensions, 0)


def render(a, kind, f, art, row):
    if kind == "free":
        return art.image, art.dpi
    if kind == "code":
        require(art.image.width * (art.image.height + math.ceil(7*art.dpi/25.4)) <= 80000000,
                "加编码后的像素过大，请核查原始 DPI")
        result = add_mirrored_code_band(art.image, f.stem, dpi=art.dpi,
                 placement="inside_auto", transparent_background=True, fallback_to_external=True)
        layout = result.layout
        require(layout.code_bbox and abs(layout.text_height_mm-2) <= .16,
                f"2 mm 编码无法清晰放置，实际字高 {layout.text_height_mm} mm")
        row.update(placement=layout.placement, code_mm=layout.text_height_mm,
                   rotation=layout.rotation_degrees)
        return result.image, art.dpi
    if kind == "canvas":
        g = canvas_geometry(a, art)
        # Preserve the accepted alpha. The GUI defaults either flatten or re-key it.
        output = Image.new("RGBA", (a.canvas_size, a.canvas_size))
        output.paste(art.image.resize(g.artwork_size, Image.Resampling.LANCZOS), g.position)
        return output, a.canvas_dpi
    spec = ChartOptions(template=kind)
    layout = dimension_chart_layout(art.image.size, *art.mm, spec)
    row[kind] = (layout.width_label, layout.height_label)
    return render_dimension_chart(art.image, *art.mm, spec), None


def verify(path, expected, dpi):
    with Image.open(path) as im:
        require(im.format == "PNG" and im.size == expected.size and im.mode == expected.mode,
                f"成品规格不符 {path}")
        if dpi is not None:
            require(all(abs(x-dpi) < .02 for x in im.info.get("dpi", (0, 0))), f"DPI 不符 {path}")
        diff = ImageChops.difference(im, expected)
        require(not diff.getbbox(alpha_only=False), f"成品像素不同，不覆盖 {path}")


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").digest()


def stage_one(tmp, path, image, dpi):
    if path.exists():
        verify(path, image, dpi)
        return path, digest(path)
    local = tmp / (uuid.uuid4().hex+".png")
    settings = {"dpi": (dpi, dpi)} if dpi is not None else {}
    image.save(local, compress_level=3, **settings)
    verify(local, image, dpi)
    return local, digest(local)


def publish(a, job):
    kind, target, local, checksum = job
    require(checked_path(a, target, kind) == target, f"目标发生变化 {target}")
    if local != target:
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=target.parent, delete=False, suffix=".tmp") as temp:
            partial = Path(temp.name)
        try:
            shutil.copyfile(local, partial)
            require(digest(partial) == checksum, f"复制校验失败 {target}")
            if os.name == "nt":
                os.rename(partial, target)
            else:
                os.link(partial, target)
        finally:
            partial.unlink(missing_ok=True)
    require(digest(target) == checksum, f"发布校验失败 {target}")


def prepare_one(a, f, values, tmp, occupied):
    initial = digest(f)
    art = load_art(a, f, values)
    row = dict(code=f.stem, mm=[round(x, 4) for x in art.mm], dpi=art.dpi, paths={}, existing=[])
    pending = []
    for kind in a.only or KINDS:
        requested = destination(a, f, kind)
        path = checked_path(a, requested, kind)
        require(str(path).casefold() not in occupied, f"目标重名 {path}")
        occupied.add(str(path).casefold())
        row["paths"][kind] = str(requested.absolute())
        if path.exists():
            row["existing"].append(kind)
        if kind == "canvas":
            row["canvas_art_px"] = canvas_geometry(a, art).artwork_size
        if tmp is not None:
            image, dpi = render(a, kind, f, art, row)
            pending.append((kind, path, *stage_one(tmp, path, image, dpi)))
            if image is not art.image:
                image.close()
    require(digest(f) == initial, f"读取过程中源图改变 {f}")
    return row, pending, initial


def run(a, tmp, completed):
    files = inputs(a)
    values = sizes(a, files)
    items, jobs, fingerprints, seen = [], [], {}, set()
    for f in files:
        try:
            row, pending, fingerprints[f] = prepare_one(a, f, values, tmp, seen)
        except Exception as exc:
            raise ValueError(f"{f.name} {exc}") from exc
        items.append(row)
        jobs.extend(pending)
    if a.apply:
        for path, sha in fingerprints.items():
            require(digest(path) == sha, f"源图发生变化 {path}")
        for job in jobs:
            publish(a, job)
            completed.append(str(job[1]))
    reused = sum(target == local for _, target, local, _ in jobs)
    return dict(mode="apply" if a.apply else "preview", count=len(files), created=len(jobs)-reused,
                reused=reused, sizes_mm=values, items=items)


def main(argv=None):
    completed = []
    try:
        a = arguments(argv)
        if a.apply:
            with tempfile.TemporaryDirectory(prefix="tattoo-print-") as folder:
                result = run(a, Path(folder), completed)
        else:
            result = run(a, None, completed)
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except Exception as exc:
        print(json.dumps(dict(error=str(exc), verified=completed), ensure_ascii=False))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
