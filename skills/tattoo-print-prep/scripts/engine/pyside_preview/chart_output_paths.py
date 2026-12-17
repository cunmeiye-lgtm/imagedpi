"""Pure chart filenames shared by background planning and UI error placeholders."""
from pathlib import Path, PureWindowsPath
import ntpath
import re

from pyside_preview.dimension_chart_templates import template_suffix


_PREFIX = re.compile(r'^([A-Za-z]+(?:-[A-Za-z]+)*)[0-9]')


def reserved_name(name):
    if hasattr(ntpath, "isreserved"):
        return ntpath.isreserved(name)
    return PureWindowsPath(name).is_reserved()


def prefix_folder_for_filename(filename) -> str:
    """Use the full ASCII letter series before digits, or the unclassified folder."""
    match = _PREFIX.match(Path(filename).stem.strip())
    prefix = match[1].upper() if match else ''
    return prefix if prefix and not reserved_name(prefix) else '未分类'


def chart_destination(root, source_filename, template, *, group_by_prefix=False) -> Path:
    """Join names only; callers validate roots and aliases before doing any I/O."""
    directory = Path(root)
    if group_by_prefix:
        directory /= prefix_folder_for_filename(source_filename)
    return directory/f'{Path(source_filename).stem}{template_suffix(template)}'
