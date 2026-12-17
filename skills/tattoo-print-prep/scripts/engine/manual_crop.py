"""Original-pixel crop geometry and immutable editor interaction state."""

from __future__ import annotations

from dataclasses import dataclass, replace
from math import ceil, floor, isfinite

CropBox = tuple[int, int, int, int]
ImageSize = tuple[int, int]
Point = tuple[float, float]


def _validate_size(image_size: ImageSize) -> None:
    if (not isinstance(image_size, tuple) or len(image_size) != 2
            or any(type(value) is not int or value < 1 for value in image_size)):
        raise ValueError("图片尺寸必须为正整数。")


def validate_crop_box(box: CropBox | None, image_size: ImageSize) -> CropBox | None:
    """Validate an exclusive-right/bottom rectangle; full image means no crop."""
    _validate_size(image_size)
    if box is None:
        return None
    if (not isinstance(box, tuple) or len(box) != 4
            or any(type(value) is not int for value in box)):
        raise ValueError("裁剪选区必须包含四个整数坐标。")
    left, top, right, bottom = box
    width, height = image_size
    if not (0 <= left < right <= width and 0 <= top < bottom <= height):
        raise ValueError("裁剪选区必须在原图范围内，且宽高至少为一个像素。")
    return None if box == (0, 0, width, height) else box


def _clamp(value: float, low: float, high: float) -> float:
    return min(high, max(low, value))


@dataclass(frozen=True)
class ViewportTransform:
    image_size: ImageSize
    scale: float
    offset: Point = (0.0, 0.0)

    def __post_init__(self) -> None:
        _validate_size(self.image_size)
        if not isfinite(self.scale) or self.scale <= 0:
            raise ValueError("预览缩放比例必须大于零。")

    @classmethod
    def fit(cls, image_size: ImageSize, viewport_size: ImageSize) -> ViewportTransform:
        _validate_size(image_size)
        _validate_size(viewport_size)
        scale = min(viewport_size[0] / image_size[0], viewport_size[1] / image_size[1])
        offset = tuple((view - size * scale) / 2 for view, size in zip(viewport_size, image_size))
        return cls(image_size, scale, offset)

    def to_image(self, point: Point) -> Point:
        return tuple(_clamp((value - offset) / self.scale, 0, size)
                     for value, offset, size in zip(point, self.offset, self.image_size))

    def to_canvas(self, point: Point) -> Point:
        return tuple(value * self.scale + offset for value, offset in zip(point, self.offset))


def box_from_points(start: Point, end: Point, image_size: ImageSize) -> CropBox:
    """Reverse drags and clicks produce a clamped rectangle of at least 1 px."""
    _validate_size(image_size)
    coordinates = []
    for first, last, limit in zip(start, end, image_size):
        low = min(limit - 1, max(0, floor(min(first, last))))
        high = int(_clamp(ceil(max(first, last)), low + 1, limit))
        coordinates.append((low, high))
    return (coordinates[0][0], coordinates[1][0], coordinates[0][1], coordinates[1][1])


def move_box(box: CropBox, delta: Point, image_size: ImageSize) -> CropBox:
    validate_crop_box(box, image_size)
    left, top, right, bottom = box
    dx = int(_clamp(round(delta[0]), -left, image_size[0] - right))
    dy = int(_clamp(round(delta[1]), -top, image_size[1] - bottom))
    return left + dx, top + dy, right + dx, bottom + dy


def resize_box(box: CropBox, handle: str, point: Point, image_size: ImageSize) -> CropBox:
    validate_crop_box(box, image_size)
    if handle not in ("n", "s", "e", "w", "nw", "ne", "sw", "se"):
        raise ValueError("未知裁剪控制点。")
    left, top, right, bottom = box
    x, y = (round(value) for value in point)
    left = int(_clamp(x, 0, right - 1)) if "w" in handle else left
    right = int(_clamp(x, left + 1, image_size[0])) if "e" in handle else right
    top = int(_clamp(y, 0, bottom - 1)) if "n" in handle else top
    bottom = int(_clamp(y, top + 1, image_size[1])) if "s" in handle else bottom
    return left, top, right, bottom


def hit_test(box: CropBox | None, point: Point, tolerance: float) -> str:
    """Return an edge/corner, move, or draw in original-image coordinates."""
    if box is None:
        return "draw"
    left, top, right, bottom = box
    x, y = point
    horizontal = "w" if abs(x - left) <= abs(x - right) else "e"
    vertical = "n" if abs(y - top) <= abs(y - bottom) else "s"
    if min(abs(x - left), abs(x - right)) > tolerance:
        horizontal = ""
    if min(abs(y - top), abs(y - bottom)) > tolerance:
        vertical = ""
    if horizontal and top - tolerance <= y <= bottom + tolerance:
        return vertical + horizontal
    if vertical and left - tolerance <= x <= right + tolerance:
        return vertical
    return "move" if left < x < right and top < y < bottom else "draw"


@dataclass(frozen=True)
class DragState:
    mode: str
    anchor: Point
    original_box: CropBox | None


@dataclass(frozen=True)
class CropEditorState:
    image_size: ImageSize
    crop_box: CropBox | None = None
    drag: DragState | None = None

    def __post_init__(self) -> None:
        normalized = validate_crop_box(self.crop_box, self.image_size)
        if normalized != self.crop_box:
            object.__setattr__(self, "crop_box", normalized)

    @property
    def selected_size(self) -> ImageSize:
        box = self.crop_box
        return (box[2] - box[0], box[3] - box[1]) if box else self.image_size

    def start_drag(self, point: Point, tolerance: float = 5) -> CropEditorState:
        mode = hit_test(self.crop_box, point, tolerance)
        return replace(self, drag=DragState(mode, point, self.crop_box))

    def update_drag(self, point: Point) -> CropEditorState:
        drag = self.drag
        if drag is None:
            return self
        if drag.mode == "draw":
            box = box_from_points(drag.anchor, point, self.image_size)
        elif drag.mode == "move":
            delta = point[0] - drag.anchor[0], point[1] - drag.anchor[1]
            box = move_box(drag.original_box, delta, self.image_size)
        else:
            box = resize_box(drag.original_box, drag.mode, point, self.image_size)
        return replace(self, crop_box=validate_crop_box(box, self.image_size))

    def end_drag(self, point: Point) -> CropEditorState:
        return replace(self.update_drag(point), drag=None)

    def cancel_drag(self) -> CropEditorState:
        return replace(self, crop_box=self.drag.original_box, drag=None) if self.drag else self

    def clear(self) -> CropEditorState:
        return replace(self, crop_box=None, drag=None)
