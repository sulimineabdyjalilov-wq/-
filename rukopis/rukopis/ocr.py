"""Распознавание рукописного текста с фото тетради через Claude (Anthropic API).

Нужен доступ к API: ключ в поле программы, переменная окружения
ANTHROPIC_API_KEY или вход через `ant auth login`.
"""
from __future__ import annotations

import base64
import json

import cv2
import numpy as np

MODEL = "claude-opus-5-5"

SYSTEM = (
    "Ты распознаёшь рукописный текст на фотографиях страниц школьной тетради "
    "(русский язык, иногда английский, формулы и цифры). Перепиши текст дословно: "
    "сохраняй разбиение на строки как на странице, орфографию, пунктуацию и ошибки "
    "автора не исправляй. Клетку, линейку, поля и пометки учителя красной ручкой "
    "игнорируй. Зачёркнутое не переписывай. Неразборчивое слово замени на [?]. "
    "Не добавляй ни пояснений, ни заголовков, ни кавычек вокруг ответа."
)


class OcrError(RuntimeError):
    pass


def _client(api_key: str | None = None):
    try:
        import anthropic
    except ImportError as e:
        raise OcrError("Не установлена библиотека anthropic: pip install anthropic") from e
    return anthropic.Anthropic(api_key=api_key) if api_key else anthropic.Anthropic()


def _jpeg_b64(img: np.ndarray, max_side: int) -> str:
    h, w = img.shape[:2]
    k = max_side / max(h, w)
    if k < 1:
        img = cv2.resize(img, None, fx=k, fy=k, interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 90])
    if not ok:
        raise OcrError("Не удалось подготовить изображение")
    return base64.standard_b64encode(buf.tobytes()).decode("ascii")


def _image_block(img, max_side):
    return {"type": "image",
            "source": {"type": "base64", "media_type": "image/jpeg", "data": _jpeg_b64(img, max_side)}}


def _call(content, api_key, output_format=None) -> str:
    import anthropic
    client = _client(api_key)
    kwargs = dict(
        model=MODEL,
        max_tokens=16000,
        system=SYSTEM,
        messages=[{"role": "user", "content": content}],
        # при отказе фильтра безопасности API само повторит запрос на другой модели
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
    )
    oc = {"effort": "high"}
    if output_format:
        oc["format"] = output_format
    kwargs["output_config"] = oc
    try:
        resp = client.beta.messages.create(**kwargs)
    except anthropic.AuthenticationError as e:
        raise OcrError("Нет доступа к Claude API: неверный или отсутствующий ключ. "
                       "Впишите ключ в поле «Ключ API» или выполните `ant auth login`.") from e
    except anthropic.PermissionDeniedError as e:
        raise OcrError(f"Ключу не хватает прав: {e.message}") from e
    except anthropic.RateLimitError as e:
        raise OcrError("Слишком много запросов — подождите минуту и повторите.") from e
    except anthropic.APIStatusError as e:
        raise OcrError(f"Ошибка API ({e.status_code}): {e.message}") from e
    except anthropic.APIConnectionError as e:
        raise OcrError("Нет связи с api.anthropic.com — проверьте интернет.") from e
    if resp.stop_reason == "refusal":
        raise OcrError("Модель отказалась обрабатывать это изображение.")
    if resp.stop_reason == "max_tokens":
        raise OcrError("Ответ оборвался: на странице слишком много текста.")
    text = "".join(b.text for b in resp.content if b.type == "text").strip()
    if not text:
        raise OcrError("Пустой ответ распознавания.")
    return text


def recognize_page(img: np.ndarray, api_key: str | None = None) -> str:
    """Фото страницы -> текст (строки как на странице)."""
    content = [_image_block(img, 2400),
               {"type": "text", "text": "Перепиши рукописный текст с этой страницы."}]
    return _call(content, api_key)


def recognize_lines(line_imgs: list[np.ndarray], api_key: str | None = None) -> list[str]:
    """Вырезанные строки -> ровно столько же строк текста (по порядку)."""
    if not line_imgs:
        return []
    content = []
    for i, im in enumerate(line_imgs, 1):
        content.append({"type": "text", "text": f"Строка {i}:"})
        content.append(_image_block(im, 1800))
    content.append({"type": "text", "text": (
        f"Выше {len(line_imgs)} вырезанных строк одной страницы. Перепиши каждую дословно. "
        f"Верни ровно {len(line_imgs)} элементов в массиве lines, по одному на строку, в том же порядке.")})
    schema = {"type": "json_schema", "schema": {
        "type": "object",
        "properties": {"lines": {"type": "array", "items": {"type": "string"}}},
        "required": ["lines"],
        "additionalProperties": False}}
    raw = _call(content, api_key, schema)
    try:
        lines = [str(s) for s in json.loads(raw)["lines"]]
    except (ValueError, KeyError, TypeError) as e:
        raise OcrError("Не удалось разобрать ответ распознавания.") from e
    lines = lines[:len(line_imgs)]
    lines += [""] * (len(line_imgs) - len(lines))
    return lines


def crop_lines(seg, pad_ratio: float = 0.35) -> list[np.ndarray]:
    """Вырезает строки страницы по результату segment_page."""
    img = seg.image
    H, W = img.shape[:2]
    out = []
    for li, ln in enumerate(seg.lines):
        ps = [p for p in seg.pieces if p.line == li]
        if not ps:
            out.append(img[max(0, ln.y0):ln.y1, :])
            continue
        pad = int((ln.y1 - ln.y0) * pad_ratio) + 4
        x0 = max(0, min(p.x0 for p in ps) - pad)
        x1 = min(W, max(p.x1 for p in ps) + pad)
        y0 = max(0, min(p.y0 for p in ps) - pad)
        y1 = min(H, max(p.y1 for p in ps) + pad)
        out.append(img[y0:y1, x0:x1])
    return out
