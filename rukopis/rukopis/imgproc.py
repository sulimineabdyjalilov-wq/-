"""Обработка изображений: загрузка, выделение чернил, контуры -> SVG-пути."""
from __future__ import annotations

import os
import numpy as np
import cv2


# ---------------------------------------------------------------- ввод/вывод
def imread(path: str) -> np.ndarray:
    """Читает картинку (BGR). Работает и с кириллицей в пути (Windows)."""
    data = np.fromfile(path, dtype=np.uint8)
    img = cv2.imdecode(data, cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError(f"Не удалось открыть изображение: {path}")
    return img


def imwrite(path: str, img: np.ndarray) -> None:
    ext = os.path.splitext(path)[1] or ".png"
    ok, buf = cv2.imencode(ext, img)
    if not ok:
        raise ValueError(f"Не удалось сохранить: {path}")
    buf.tofile(path)


def load_pages(path: str) -> list[np.ndarray]:
    """Картинка или PDF (если установлен PyMuPDF) -> список страниц BGR."""
    if path.lower().endswith(".pdf"):
        try:
            import pymupdf as fitz
        except ImportError:
            try:
                import fitz  # старое имя PyMuPDF
            except ImportError as e:
                raise RuntimeError(
                "Для PDF-сканов установите PyMuPDF: pip install pymupdf\n"
                "или сохраните страницы как JPG/PNG.") from e
        pages = []
        doc = fitz.open(path)
        for page in doc:
            pix = page.get_pixmap(dpi=300)
            arr = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.h, pix.w, pix.n)
            if pix.n == 4:
                arr = cv2.cvtColor(arr, cv2.COLOR_RGBA2BGR)
            elif pix.n == 3:
                arr = cv2.cvtColor(arr, cv2.COLOR_RGB2BGR)
            else:
                arr = cv2.cvtColor(arr, cv2.COLOR_GRAY2BGR)
            pages.append(arr)
        return pages
    return [imread(path)]


# ---------------------------------------------------------------- чернила
def to_gray(img: np.ndarray) -> np.ndarray:
    if img.ndim == 2:
        return img
    return cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)


def normalize_background(gray: np.ndarray) -> np.ndarray:
    """Убирает неравномерное освещение (тени от телефона и т.п.)."""
    h, w = gray.shape
    k = max(15, (min(h, w) // 25) | 1)
    bg = cv2.dilate(gray, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7)))
    bg = cv2.medianBlur(bg, k if k < 255 else 255)
    norm = cv2.divide(gray.astype(np.float32), bg.astype(np.float32) + 1, scale=255)
    return np.clip(norm, 0, 255).astype(np.uint8)


def ink_mask(img: np.ndarray, sensitivity: float = 0.5, remove_lines: bool = False,
             min_area: int = 12) -> np.ndarray:
    """Маска чернил (255 = чернила).

    sensitivity 0..1: больше — ловит более светлые штрихи (и больше мусора).
    remove_lines: убрать клетку/линейку тетради.
    """
    if img.ndim == 3:
        # синие/фиолетовые ручки темнее всего в красном канале,
        # а голубая клетка там светлая — берём смесь яркости и красного.
        b, g, r = cv2.split(img)
        gray = cv2.addWeighted(to_gray(img), 0.5, r, 0.5, 0)
    else:
        gray = img
    norm = normalize_background(gray)
    otsu, _ = cv2.threshold(norm, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    # Otsu на тетради часто делит «бумага | клетка+чернила» (клетки много, чернил мало).
    # Поэтому порог не выше середины между сердцевиной штрихов и бумагой.
    dark = norm[norm < otsu]
    if dark.size > 50:
        core = float(np.percentile(dark, 8))
        otsu = min(otsu, core + 0.55 * (250 - core))
    t = float(np.clip(otsu, 110, 215)) + (sensitivity - 0.5) * 60
    mask = (norm < t).astype(np.uint8) * 255

    if remove_lines:
        cleaned = _remove_ruling(mask)
        # длинные линии, тёмные как сами чернила (подчёркивание, зачёркивание
        # ручкой), возвращаем — убираем только светлую клетку/линейку
        removed = (mask > 0) & (cleaned == 0)
        if removed.any():
            ink_px = norm[cleaned > 0]
            core = float(np.percentile(ink_px, 25)) if ink_px.size else 80.0
            keep = removed & (cv2.GaussianBlur(norm, (5, 5), 0) < core + 0.35 * (250 - core))
            cleaned[keep] = 255
        mask = cleaned

    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))
    return remove_specks(mask, min_area)


def _remove_ruling(mask: np.ndarray) -> np.ndarray:
    """Удаляет длинные тонкие горизонтальные и вертикальные линии (клетку, поля).

    Пиксель считается линией, если он лежит в длинном прямом отрезке
    И поперёк этого отрезка штрих тонкий — так буквы, пересекающие
    клетку, не режутся.
    """
    h, w = mask.shape
    t = max(2, int(round(min(h, w) / 700)))       # ожидаемая толщина линии клетки
    L_h, L_v = max(25, w // 12), max(25, h // 12)
    rect = lambda kw, kh: cv2.getStructuringElement(cv2.MORPH_RECT, (kw, kh))
    hl = cv2.morphologyEx(mask, cv2.MORPH_OPEN, rect(L_h, 1))
    hl &= ~cv2.morphologyEx(mask, cv2.MORPH_OPEN, rect(1, t + 2))
    vl = cv2.morphologyEx(mask, cv2.MORPH_OPEN, rect(1, L_v))
    vl &= ~cv2.morphologyEx(mask, cv2.MORPH_OPEN, rect(t + 2, 1))
    out = mask & ~(hl | vl)
    # залатать мелкие разрывы букв в местах пересечения с линиями
    return cv2.morphologyEx(out, cv2.MORPH_CLOSE, rect(2, 2))


def remove_specks(mask: np.ndarray, min_area: int) -> np.ndarray:
    n, lab, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    keep = np.zeros(n, np.uint8)
    keep[1:] = (stats[1:, cv2.CC_STAT_AREA] >= min_area).astype(np.uint8) * 255
    return keep[lab]


# ---------------------------------------------------------------- контуры
def mask_to_polys(mask: np.ndarray, upscale: int = 2, eps: float = 0.35) -> list[np.ndarray]:
    """Маска -> список замкнутых контуров (float, в пикселях исходной маски).

    Внешние контуры и дырки возвращаются вместе — рисовать с fill-rule evenodd.
    """
    if mask.size == 0 or not mask.any():
        return []
    m = mask
    if upscale > 1:
        m = cv2.resize(mask, None, fx=upscale, fy=upscale, interpolation=cv2.INTER_CUBIC)
        m = cv2.GaussianBlur(m, (3, 3), 0)
        m = ((m > 127) * 255).astype(np.uint8)
    contours, _ = cv2.findContours(m, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_NONE)
    polys = []
    for c in contours:
        if len(c) < 6:
            continue
        pts = c[:, 0, :].astype(np.float32)
        pts = _smooth_closed(pts, 2)
        approx = cv2.approxPolyDP(pts.reshape(-1, 1, 2), eps * upscale, True)[:, 0, :]
        if len(approx) < 3:
            continue
        polys.append(approx.astype(np.float32) / upscale)
    return polys


def _smooth_closed(pts: np.ndarray, r: int) -> np.ndarray:
    if len(pts) < 2 * r + 3:
        return pts
    k = 2 * r + 1
    padded = np.concatenate([pts[-r:], pts, pts[:r]])
    ker = np.ones(k, np.float32) / k
    x = np.convolve(padded[:, 0], ker, mode="valid")
    y = np.convolve(padded[:, 1], ker, mode="valid")
    return np.stack([x, y], 1)


def polys_to_path(polys, prec: int = 2, smooth: bool = True) -> str:
    """Контуры -> атрибут d для <path>. smooth: сглаживание Catmull-Rom."""
    parts = []
    f = f"{{:.{prec}f}}"

    def p(x, y):
        return f.format(x).rstrip("0").rstrip(".") + "," + f.format(y).rstrip("0").rstrip(".")

    for poly in polys:
        pts = np.asarray(poly, dtype=np.float64)
        n = len(pts)
        if n < 3:
            continue
        if not smooth or n < 4:
            parts.append("M" + " L".join(p(*q) for q in pts) + "Z")
            continue
        seg = ["M" + p(*pts[0])]
        for i in range(n):
            p0, p1, p2, p3 = pts[i - 1], pts[i], pts[(i + 1) % n], pts[(i + 2) % n]
            c1 = p1 + (p2 - p0) / 6.0
            c2 = p2 - (p3 - p1) / 6.0
            seg.append("C" + p(*c1) + " " + p(*c2) + " " + p(*p2))
        parts.append("".join(seg) + "Z")
    return "".join(parts)


def fill_polys(canvas_mask: np.ndarray, polys, scale: float = 1.0, offset=(0.0, 0.0)) -> None:
    """Растеризует контуры (even-odd) в маску uint8: точка -> точка*scale + offset."""
    if not polys:
        return
    shift = 3
    off = np.asarray(offset, dtype=np.float64)
    arrs = [np.round((np.asarray(pl, dtype=np.float64) * scale + off) * (1 << shift)).astype(np.int32)
            for pl in polys if len(pl) >= 3]
    if not arrs:
        return
    tmp = np.zeros_like(canvas_mask)
    cv2.fillPoly(tmp, arrs, 255, lineType=cv2.LINE_AA, shift=shift)
    np.maximum(canvas_mask, tmp, out=canvas_mask)
