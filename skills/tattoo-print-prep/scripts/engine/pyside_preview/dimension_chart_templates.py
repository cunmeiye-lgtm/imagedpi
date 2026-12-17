"""Immutable names shared by chart selection, rendering and output planning."""

_TEMPLATES = (("original", "原尺寸", "_尺寸图.png"),
              ("padded", "加1cm", "_尺寸图_加1cm.png"))


def templates_for_mode(mode: str) -> tuple[str, ...]:
    if isinstance(mode, str) and mode == "both":
        return tuple(item[0] for item in _TEMPLATES)
    return (_template(mode)[0],)


def template_label(template: str) -> str:
    return _template(template)[1]


def template_suffix(template: str) -> str:
    return _template(template)[2]


def _template(template):
    for item in _TEMPLATES:
        if isinstance(template, str) and template == item[0]:
            return item
    raise ValueError("尺寸图模板须为 original 或 padded，输出模式还可选择 both")
