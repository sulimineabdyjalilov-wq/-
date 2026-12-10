"""Поиск системного шрифта с кириллицей (для подписей в шаблоне)."""
import os
from PIL import ImageFont

_CANDIDATES = [
    r"C:\Windows\Fonts\arial.ttf", r"C:\Windows\Fonts\segoeui.ttf",
    "/System/Library/Fonts/Supplemental/Arial.ttf", "/Library/Fonts/Arial.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/TTF/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
]


def find_font_path():
    for p in _CANDIDATES:
        if os.path.exists(p):
            return p
    return None


def get_font(size_px: int):
    p = find_font_path()
    if p:
        return ImageFont.truetype(p, size_px)
    try:
        return ImageFont.load_default(size=size_px)
    except TypeError:
        return ImageFont.load_default()
