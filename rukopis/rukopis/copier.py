"""Копия тетради по чернилам: фото/сканы/PDF страниц -> SVG без распознавания текста.

Ничего не «читается»: чернила просто вырезаются с бумаги и переносятся
в SVG как есть, поэтому копируется всё — ошибки, зачёркивания, помарки,
нажим ручки (в режиме «точная копия»).

Шаги для каждой страницы:
1. найти лист на фото и выпрямить перспективу (если снимали под углом);
2. найти шаг клетки/линейки -> реальный масштаб в мм;
3. отделить чернила от бумаги, клетки и теней;
4. записать SVG: векторные контуры или точную картинку чернил с прозрачностью.
"""
from __future__ import annotations

import base64
import os
import re
from dataclasses import dataclass, field

import cv2
import numpy as np

from .imgproc import ink_mask, load_pages, mask_to_polys, polys_to_path, normalize_background


@dataclass
class CopyOptions:
    flatten: bool = True            # выпрямлять лист на фото
    remove_lines: bool = True       # убирать клетку/линейку/поля
    sensitivity: float = 0.5
    mode: str = "vector"            # vector — контуры; exact — точная копия чернил (картинка в SVG)
    color_mode: str = "original"    # original — цвета как на фото; fixed — один цвет
    fixed_color: str = "#1b2a80"
    background: str = "none"        # none | white | grid (клетка как в оригинале)
    cell_mm: float = 5.0            # размер клетки в тетради
    page_width_mm: float = 165.0    # если клетку найти не удалось — ширина листа
    work_side: int = 3000           # рабочее разрешение (длинная сторона, px)


@dataclass
class PageCopy:
    svg: str
    preview: np.ndarray             # BGR, чернила на белом (для просмотра)
    width_mm: float
    height_mm: float
    cell_px: float | None
    flattened: bool
    notes: list = field(default_factory=list)


# ------------------------------------------------------------- выпрямление
def _order_quad(pts):
    pts = np.asarray(pts, np.float32).reshape(4, 2)
    s = pts.sum(1)
    d = np.diff(pts, axis=1).ravel()
    return np.float32([pts[np.argmin(s)], pts[np.argmin(d)], pts[np.argmax(s)], pts[np.argmax(d)]])


def find_page(img: np.ndarray):
    """Ищет лист бумаги (светлый четырёхугольник). Возвращает 4 угла или None."""
    h, w = img.shape[:2]
    k = 800 / max(h, w)
    small = cv2.resize(img, None, fx=k, fy=k, interpolation=cv2.INTER_AREA) if k < 1 else img.copy()
    k = min(k, 1.0)
    hsv = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
    v = cv2.GaussianBlur(hsv[:, :, 2], (5, 5), 0)
    sat = hsv[:, :, 1]
    best = None
    for thr_v in (None, 140, 170, 110):
        if thr_v is None:
            t, _ = cv2.threshold(v, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
            thr_v = t
        paper = ((v > thr_v) & (sat < 90)).astype(np.uint8) * 255
        paper = cv2.morphologyEx(paper, cv2.MORPH_CLOSE, np.ones((15, 15), np.uint8))
        paper = cv2.morphologyEx(paper, cv2.MORPH_OPEN, np.ones((9, 9), np.uint8))
        cnts, _ = cv2.findContours(paper, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        if not cnts:
            continue
        c = max(cnts, key=cv2.contourArea)
        area = cv2.contourArea(c)
        if area < 0.25 * small.shape[0] * small.shape[1]:
            continue
        hull = cv2.convexHull(c)
        peri = cv2.arcLength(hull, True)
        for eps in (0.02, 0.03, 0.05, 0.08):
            q = cv2.approxPolyDP(hull, eps * peri, True)
            if len(q) == 4:
                break
        else:
            r = cv2.minAreaRect(hull)
            q = cv2.boxPoints(r)
        q = _order_quad(q)
        # лист уже занимает почти всё фото (скан) — выпрямлять нечего
        x, y, bw, bh = cv2.boundingRect(q.astype(np.int32))
        touches = x <= 3 and y <= 3 and x + bw >= small.shape[1] - 3 and y + bh >= small.shape[0] - 3
        if touches:
            return None
        best = q / k
        break
    return best


def flatten_page(img: np.ndarray, quad) -> np.ndarray:
    tl, tr, br, bl = quad
    wa = max(np.linalg.norm(tr - tl), np.linalg.norm(br - bl))
    ha = max(np.linalg.norm(bl - tl), np.linalg.norm(br - tr))
    dst = np.float32([[0, 0], [wa - 1, 0], [wa - 1, ha - 1], [0, ha - 1]])
    M = cv2.getPerspectiveTransform(np.float32(quad), dst)
    out = cv2.warpPerspective(img, M, (int(wa), int(ha)), flags=cv2.INTER_CUBIC,
                              borderMode=cv2.BORDER_REPLICATE)
    # срезаем 0.6% по краям: там обычно тень от края листа
    m = int(0.006 * max(out.shape[:2]))
    return out[m:out.shape[0] - m, m:out.shape[1] - m] if m else out


# ------------------------------------------------------------- клетка / масштаб
def detect_grid(img: np.ndarray, ink: np.ndarray):
    """Шаг и сдвиг клетки/линейки в px: (period, phase_x, phase_y, vertical_lines) или None."""
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
    norm = normalize_background(gray).astype(np.float32)
    faint = np.clip(250 - norm, 0, 60)
    faint[cv2.dilate(ink, np.ones((5, 5), np.uint8)) > 0] = 0
    res = []
    for axis in (1, 0):            # 1: профиль по строкам (горизонтальные линии)
        prof = faint.sum(axis)
        n = len(prof)
        win = 61
        if n > win:   # убираем плавный тренд (тени), оставляем частые линии
            prof = prof - np.convolve(np.pad(prof, win // 2, mode="edge"), np.ones(win) / win, mode="valid")
        if n < 100:
            res.append(None)
            continue
        f = np.fft.rfft(prof - prof.mean(), n=2 * n)
        ac = np.fft.irfft(f * np.conj(f))[:n]
        ac /= ac[0] + 1e-9
        lo, hi = max(8, n // 300), min(n // 4, 400)
        if hi <= lo:
            res.append(None)
            continue
        seg = ac[lo:hi]
        # первый заметный пик (а не самый высокий — иначе вместо клетки найдётся строка = 2 клетки)
        peaks = [i for i in range(1, len(seg) - 1) if seg[i] >= seg[i - 1] and seg[i] >= seg[i + 1]]
        if not peaks:
            res.append(None)
            continue
        top = max(seg[i] for i in peaks)
        p = lo + next(i for i in peaks if seg[i] >= 0.8 * top)
        if ac[p] < 0.25:
            res.append(None)
            continue
        # уточняем период по дальнему кратному пику
        k = max(1, int(n * 0.5 / p))
        period = float(p)
        if k > 1:
            q, r = k * p, k // 2 + 2
            a0 = max(lo, q - r)
            win = ac[a0:min(n, q + r + 1)]
            if len(win):
                period = (a0 + int(np.argmax(win))) / k
        idx = np.arange(n)
        ph = np.angle(np.sum(prof * np.exp(-2j * np.pi * idx / period)))
        phase = (-ph / (2 * np.pi) * period) % period
        res.append((period, phase, float(ac[p])))
    rows, cols = res
    if rows is None and cols is None:
        return None
    if rows is not None and cols is not None and abs(cols[0] - rows[0]) / rows[0] < 0.25:
        # клетка: (шаг по x, шаг по y, сдвиг x, сдвиг y, есть вертикальные)
        return dict(px=cols[0], py=rows[0], ox=cols[1], oy=rows[1], vertical=True)
    if rows is not None:
        return dict(px=rows[0], py=rows[0], ox=0.0, oy=rows[1], vertical=False)   # линейка
    return None


# ------------------------------------------------------------- чернила
def ink_alpha(img: np.ndarray, mask: np.ndarray) -> np.ndarray:
    """Плавная «прозрачность» чернил 0..255 — сохраняет нажим и края штрихов."""
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    b, g, r = cv2.split(img)
    gray = cv2.addWeighted(gray, 0.5, r, 0.5, 0)
    norm = normalize_background(gray).astype(np.float32)
    core = norm[mask > 0]
    dark = float(np.percentile(core, 10)) if core.size else 60.0
    a = (250.0 - norm) / max(250.0 - dark, 30.0)
    a = np.clip(a, 0, 1)
    region = cv2.dilate(mask, np.ones((3, 3), np.uint8)) > 0
    a[~region] = 0
    return (a * 255).astype(np.uint8)


def _hex(c):
    c = c.lstrip("#")
    return int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)


def _png_b64(rgba: np.ndarray) -> str:
    ok, buf = cv2.imencode(".png", rgba, [cv2.IMWRITE_PNG_COMPRESSION, 6])
    return base64.standard_b64encode(buf.tobytes()).decode("ascii")


# ------------------------------------------------------------- страница
def copy_page(img: np.ndarray, o: CopyOptions) -> PageCopy:
    notes = []
    flattened = False
    if o.flatten:
        q = find_page(img)
        if q is not None:
            img = flatten_page(img, q)
            flattened = True
            notes.append("лист выпрямлен")
    h, w = img.shape[:2]
    k = o.work_side / max(h, w)
    if abs(k - 1) > 0.05:
        img = cv2.resize(img, None, fx=k, fy=k, interpolation=cv2.INTER_AREA if k < 1 else cv2.INTER_CUBIC)
    h, w = img.shape[:2]

    min_area = max(4, (h * w) // 1_500_000)
    mask = ink_mask(img, sensitivity=o.sensitivity, remove_lines=o.remove_lines, min_area=min_area)
    grid = detect_grid(img, mask)
    if grid and grid["vertical"] and abs(grid["px"] / grid["py"] - 1) > 0.01:
        # клетка квадратная: выравниваем пропорции листа после выпрямления
        fy = grid["px"] / grid["py"]
        img = cv2.resize(img, (w, int(round(h * fy))), interpolation=cv2.INTER_CUBIC)
        h = img.shape[0]
        mask = ink_mask(img, sensitivity=o.sensitivity, remove_lines=o.remove_lines, min_area=min_area)
        grid = dict(grid, py=grid["px"], oy=grid["oy"] * fy)
        notes.append(f"пропорции исправлены по клетке ({(fy - 1) * 100:+.1f}%)")
    if grid:
        ppm = grid["px"] / o.cell_mm
        notes.append(f"{'клетка' if grid['vertical'] else 'линейка'} найдена, масштаб {ppm:.1f} px/мм")
    else:
        ppm = w / o.page_width_mm
        notes.append("клетка не найдена — масштаб по ширине листа")
    wmm, hmm = w / ppm, h / ppm

    o_svg = [f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
             f'width="{wmm:.2f}mm" height="{hmm:.2f}mm" viewBox="0 0 {w} {h}">']
    if o.background in ("white", "grid"):
        o_svg.append(f'<rect width="{w}" height="{h}" fill="#fdfdfb"/>')
    if o.background == "grid":
        if grid:
            period, px, py, vert = grid["px"], grid["ox"], grid["oy"], grid["vertical"]
        else:
            period, px, py, vert = o.cell_mm * ppm, 0.0, 0.0, True
        sw = max(1.0, ppm * 0.12)
        lines = []
        y = py % period
        while y < h:
            lines.append(f"M0 {y:.1f}H{w}")
            y += period
        if vert:
            x = px % period
            while x < w:
                lines.append(f"M{x:.1f} 0V{h}")
                x += period
        o_svg.append(f'<path d="{"".join(lines)}" stroke="#9db8de" stroke-width="{sw:.1f}" fill="none"/>')

    preview = np.full_like(img, 255)
    if o.mode == "exact":
        # точная копия: картинка чернил с прозрачностью (нажим, края, оттенки — как на фото)
        k = 12.0 / ppm      # ~300 dpi достаточно и для печати, и по размеру файла
        if k < 0.95:
            img_e = cv2.resize(img, None, fx=k, fy=k, interpolation=cv2.INTER_AREA)
            mask_e = (cv2.resize(mask, (img_e.shape[1], img_e.shape[0]), interpolation=cv2.INTER_AREA) > 60).astype(np.uint8) * 255
        else:
            k, img_e, mask_e = 1.0, img, mask
        alpha = ink_alpha(img_e, mask_e)
        rgb = np.zeros_like(img_e)
        if o.color_mode == "fixed":
            r, g, b = _hex(o.fixed_color)
            rgb[:] = (b, g, r)
        else:
            # один цвет на штрих (медиана его самых тёмных пикселей): красная пометка
            # учителя остаётся красной, а PNG сжимается в разы лучше
            n, lab, st, _ = cv2.connectedComponentsWithStats(
                cv2.dilate(mask_e, np.ones((3, 3), np.uint8)), connectivity=8)
            for i in range(1, n):
                x, y, bw, bh, _a = st[i]
                sub = lab[y:y + bh, x:x + bw] == i
                px_ = img_e[y:y + bh, x:x + bw][sub & (mask_e[y:y + bh, x:x + bw] > 0)]
                if len(px_) == 0:
                    continue
                lum = px_.sum(1)
                col = np.median(px_[lum <= np.median(lum)], 0)
                rgb[y:y + bh, x:x + bw][sub] = col
        rgb[alpha == 0] = 0
        rgba = np.dstack([rgb, alpha])
        ys, xs = np.nonzero(alpha)
        if len(xs):
            x0, x1, y0, y1 = xs.min(), xs.max() + 1, ys.min(), ys.max() + 1
            crop = rgba[y0:y1, x0:x1]
            o_svg.append(f'<image x="{x0 / k:.1f}" y="{y0 / k:.1f}" width="{(x1 - x0) / k:.1f}" '
                         f'height="{(y1 - y0) / k:.1f}" preserveAspectRatio="none" '
                         f'xlink:href="data:image/png;base64,{_png_b64(crop)}"/>')
        a = alpha.astype(np.float32)[..., None] / 255
        prev_small = (255 * (1 - a) + rgb * a).astype(np.uint8)
        preview = cv2.resize(prev_small, (w, h), interpolation=cv2.INTER_LINEAR) if k != 1.0 else prev_small
    else:
        n, lab, st, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
        by_color: dict[str, list[str]] = {}
        for i in range(1, n):
            x, y, bw, bh, _a = st[i]
            x0, y0 = max(0, x - 2), max(0, y - 2)
            x1, y1 = min(w, x + bw + 2), min(h, y + bh + 2)
            sub = (lab[y0:y1, x0:x1] == i).astype(np.uint8) * 255
            polys = mask_to_polys(sub, upscale=2, eps=0.25)
            if not polys:
                continue
            if o.color_mode == "original":
                px_ = img[y0:y1, x0:x1][sub > 0]
                lum = px_.sum(1)
                core = px_[lum <= np.median(lum)]
                b, g, r = np.median(core, 0).astype(int)
                col = f"#{r:02x}{g:02x}{b:02x}"
            else:
                col = o.fixed_color
            polys = [p + np.float32([x0, y0]) for p in polys]
            by_color.setdefault(col, []).append(polys_to_path(polys, prec=1))
            rr, gg, bb = _hex(col)
            preview[y0:y1, x0:x1][sub > 0] = (bb, gg, rr)
        for col, paths in by_color.items():
            o_svg.append(f'<path fill="{col}" fill-rule="evenodd" d="{"".join(paths)}"/>')
    o_svg.append("</svg>")
    return PageCopy("\n".join(o_svg), preview, wmm, hmm, grid["px"] if grid else None, flattened, notes)


# ------------------------------------------------------------- вся тетрадь
def natural_key(path: str):
    """IMG_2.jpg раньше IMG_10.jpg."""
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", os.path.basename(path))]


IMG_EXT = {".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff", ".webp", ".pdf"}


def collect_files(paths) -> list[str]:
    out = []
    for p in paths:
        if os.path.isdir(p):
            out += [os.path.join(p, f) for f in os.listdir(p) if os.path.splitext(f)[1].lower() in IMG_EXT]
        else:
            out.append(p)
    return out


def copy_notebook(files: list[str], out_dir: str, o: CopyOptions, make_pdf: bool = False,
                  progress=None, sort: bool = True) -> list[str]:
    """Копирует все страницы. progress(i, total, text). Возвращает пути SVG."""
    os.makedirs(out_dir, exist_ok=True)
    files = sorted(files, key=natural_key) if sort else list(files)
    # сначала считаем страницы (PDF может содержать много)
    jobs = []
    for f in files:
        if f.lower().endswith(".pdf"):
            n = _pdf_pages(f)
            jobs += [(f, i) for i in range(n)]
        else:
            jobs.append((f, None))
    written, pdf_imgs = [], []
    for k, (f, pi) in enumerate(jobs, 1):
        if progress:
            progress(k - 1, len(jobs), f"Страница {k} из {len(jobs)}: {os.path.basename(f)}")
        img = _pdf_page(f, pi) if pi is not None else load_pages(f)[0]
        res = copy_page(img, o)
        path = os.path.join(out_dir, f"страница_{k:03d}.svg")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(res.svg)
        written.append(path)
        if make_pdf:
            pdf_imgs.append((res.preview, res.width_mm, res.height_mm))
    if make_pdf and pdf_imgs:
        from PIL import Image
        ims = []
        for prev, wmm, hmm in pdf_imgs:
            im = Image.fromarray(cv2.cvtColor(prev, cv2.COLOR_BGR2RGB))
            dpi = im.width / (wmm / 25.4)
            im.info["dpi"] = (dpi, dpi)
            ims.append((im, dpi))
        ims[0][0].save(os.path.join(out_dir, "тетрадь_копия.pdf"), save_all=True,
                       append_images=[i for i, _ in ims[1:]], resolution=ims[0][1])
    if progress:
        progress(len(jobs), len(jobs), f"Готово: {len(jobs)} стр.")
    return written


def _pdf_mod():
    try:
        import pymupdf
        return pymupdf
    except ImportError:
        try:
            import fitz
            return fitz
        except ImportError as e:
            raise RuntimeError("Для PDF установите PyMuPDF: pip install pymupdf") from e


def _pdf_pages(path):
    with _pdf_mod().open(path) as d:
        return d.page_count


def _pdf_page(path, i, dpi=300):
    with _pdf_mod().open(path) as d:
        pix = d[i].get_pixmap(dpi=dpi)
        arr = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.h, pix.w, pix.n)
        code = {4: cv2.COLOR_RGBA2BGR, 3: cv2.COLOR_RGB2BGR, 1: cv2.COLOR_GRAY2BGR}[pix.n]
        return cv2.cvtColor(arr, code)
