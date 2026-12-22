"""Выбор картинки для поста: находим варианты, скачиваем, меряем, берём лучший.

В лентах часто лежат миниатюры, а нормальная картинка есть на странице новости.
Поэтому проверяем все варианты. Если хорошей нет, пост выходит без картинки.
"""
import html
import io
import re

import numpy as np
import requests
from PIL import Image

import config

UA = {"User-Agent": "good-news-bot/1.0"}
MAX_BYTES = 15_000_000
Image.MAX_IMAGE_PIXELS = 80_000_000

# заглушки изданий: логотип вместо фотографии
STUB_RE = re.compile(r"lenta_og|placeholder|no[-_]?image|default[-_](?:image|og|share)|"
                     r"(?:^|[/_-])logo(?:[._-]|$)|/favicon", re.I)

OG_PATTERNS = (
    r'<meta[^>]+property=["\']og:image(?::url|:secure_url)?["\'][^>]+content=(["\'])(.+?)\1',
    r'<meta[^>]+content=(["\'])([^"\']+)\1[^>]+property=["\']og:image["\']',
    r'<meta[^>]+name=["\']twitter:image(?::src)?["\'][^>]+content=(["\'])(.+?)\1',
    r'<meta[^>]+content=(["\'])([^"\']+)\1[^>]+name=["\']twitter:image["\']',
)


def larger(url: str) -> str:
    """Адрес той же картинки покрупнее — для изданий, где он известен."""
    url = re.sub(r"(ichef\.bbci\.co\.uk/(?:ace/\w+|news))/\d+/", r"\1/1024/", url)
    return re.sub(r"(scx\d\.b-cdn\.net/csz/news)/tmb/", r"\1/800a/", url)


def page_images(link: str) -> list:
    """Картинки, которые издание само предлагает для соцсетей."""
    try:
        resp = requests.get(link, timeout=10, headers=UA)
        resp.raise_for_status()
        head = resp.text[:400_000]
    except requests.RequestException:
        return []
    found = []
    for pattern in OG_PATTERNS:
        for m in re.finditer(pattern, head, re.I):
            url = html.unescape(m.group(2)).strip()
            if url.startswith("//"):
                url = "https:" + url
            if url.startswith("http"):
                found.append(url)
    return found


def download(url: str) -> bytes:
    with requests.get(url, timeout=15, headers=UA, stream=True) as resp:
        resp.raise_for_status()
        data = b""
        for chunk in resp.iter_content(65536):
            data += chunk
            if len(data) > MAX_BYTES:
                raise ValueError("файл слишком большой")
        return data


def measure(img: Image.Image) -> dict:
    """Размер, резкость, доля настоящих деталей и сила «квадратиков» JPEG."""
    w, h = img.size
    g = np.asarray(img.convert("L"), dtype=np.float32)
    # резкость на общей ширине, чтобы сравнивать картинки разного размера
    small = img.convert("L")
    if w > 640:
        small = small.resize((640, max(1, round(h * 640 / w))), Image.LANCZOS)
    s = np.asarray(small, dtype=np.float32)
    lap = 4 * s[1:-1, 1:-1] - s[:-2, 1:-1] - s[2:, 1:-1] - s[1:-1, :-2] - s[1:-1, 2:]
    # растянутая картинка почти не меняется, если сжать её вдвое и вернуть
    half = img.convert("L").resize((max(1, w // 2), max(1, h // 2)), Image.LANCZOS).resize((w, h), Image.BICUBIC)
    lost = np.abs(g - np.asarray(half, dtype=np.float32))
    grad = np.abs(np.diff(g, axis=1))
    # квадратики: на границах 8×8 перепад заметно больше, чем внутри
    steps = grad.mean(axis=0)
    edge = np.arange(len(steps)) % 8 == 7
    return {"w": w, "h": h,
            "sharp": float(lap.std()),
            "detail": float(lost.mean() / (grad.mean() + 0.5)),
            "block": float((steps[edge].mean() + 0.3) / (steps[~edge].mean() + 0.3)) if w > 16 else 9.0,
            "colors": float(g.std())}
