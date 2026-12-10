"""Тетрадь (фото/скан) -> SVG: рукописный текст превращается в векторные контуры."""
from __future__ import annotations

import numpy as np
import cv2

from .imgproc import ink_mask, mask_to_polys, polys_to_path


def page_to_svg(img: np.ndarray, sensitivity: float = 0.5, remove_lines: bool = True,
                color_mode: str = "original", fixed_color: str = "#1b2a80",
                keep_background: bool = False, max_side: int = 3500) -> str:
    """color_mode: 'original' — цвет каждого штриха как на фото; 'fixed' — один цвет."""
    h, w = img.shape[:2]
    scale = 1.0
    if max(h, w) > max_side:
        scale = max_side / max(h, w)
        img = cv2.resize(img, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
        h, w = img.shape[:2]
    mask = ink_mask(img, sensitivity=sensitivity, remove_lines=remove_lines,
                    min_area=max(5, h * w // 300000))
    n, lab, st, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)

    out = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" '
           f'viewBox="0 0 {w} {h}">']
    if keep_background:
        out.append(f'<rect width="{w}" height="{h}" fill="#ffffff"/>')
    by_color: dict[str, list[str]] = {}
    for i in range(1, n):
        x, y, bw, bh, a = st[i]
        pad = 2
        x0, y0 = max(0, x - pad), max(0, y - pad)
        x1, y1 = min(w, x + bw + pad), min(h, y + bh + pad)
        sub = (lab[y0:y1, x0:x1] == i).astype(np.uint8) * 255
        polys = mask_to_polys(sub, upscale=2 if max(bw, bh) < 400 else 1)
        if not polys:
            continue
        polys = [p + np.float32([x0, y0]) for p in polys]
        if color_mode == "original":
            px = img[y0:y1, x0:x1][sub > 0]
            # берём более тёмную половину пикселей — сердцевину штриха
            lum = px.sum(1)
            core = px[lum <= np.median(lum)]
            b, g, r = np.median(core, 0).astype(int)
            col = f"#{r:02x}{g:02x}{b:02x}"
        else:
            col = fixed_color
        by_color.setdefault(col, []).append(polys_to_path(polys, prec=1))
    for col, paths in by_color.items():
        out.append(f'<path fill="{col}" fill-rule="evenodd" d="{"".join(paths)}"/>')
    out.append("</svg>")
    return "\n".join(out)
