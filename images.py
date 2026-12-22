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

# не фотографии: логотип-заглушка или плашка издания с заголовком поверх снимка
STUB_RE = re.compile(r"lenta_og|lenta\.ru/.*/share_|placeholder|no[-_]?image|default[-_](?:image|og|share)|"
                     r"(?<!no)[/_-]logo(?:[._-]|$)|/favicon", re.I)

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


def page_images(link: str, feed_image: str = "") -> list:
    """Картинки со страницы новости: сначала тот же снимок в других размерах,
    затем то, что издание предлагает для соцсетей."""
    try:
        resp = requests.get(link, timeout=10, headers=UA)
        resp.raise_for_status()
        head = resp.text[:600_000]
    except requests.RequestException:
        return []
    found = []
    # у Ленты размеры одного снимка лежат в одной папке, рядом с миниатюрой
    if "icdn.lenta.ru/images/" in feed_image or "://lenta.ru/" in link:
        photos = re.findall(r"https://icdn\.lenta\.ru/images/[\w/]+/(?:owl_)?(?:detail|wide)_[\w.]+\.(?:jpg|png)", head)
        folder = feed_image.rsplit("/", 1)[0]
        same = [p for p in photos if folder and p.startswith(folder)]
        found += list(dict.fromkeys(same or photos[:1]))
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


def problem(img: Image.Image) -> str:
    """Почему картинка не годится. Пустая строка — всё в порядке."""
    w, h = img.size
    if max(w, h) < config.IMAGE_MIN_LONG or min(w, h) < config.IMAGE_MIN_SHORT:
        return f"мелкая, {w}×{h}"
    if max(w, h) / min(w, h) > config.IMAGE_MAX_RATIO:
        return f"слишком вытянутая, {w}×{h}"
    gray = img.convert("L")
    g = np.asarray(gray, dtype=np.float32)
    if g.std() < 4:
        return "пустая, один цвет"
    # Резкость меряем на общей ширине, чтобы сравнивать картинки разного размера.
    if w > 640:
        gray = gray.resize((640, max(3, round(h * 640 / w))), Image.LANCZOS)
    s = np.asarray(gray, dtype=np.float32)
    lap = 4 * s[1:-1, 1:-1] - s[:-2, 1:-1] - s[2:, 1:-1] - s[1:-1, :-2] - s[1:-1, 2:]
    sharp = float(lap.std())
    # «Квадратики» JPEG: на границах блоков 8×8 перепад больше, чем внутри.
    steps = np.abs(np.diff(g, axis=1)).mean(axis=0)
    edge = np.arange(len(steps)) % 8 == 7
    blocks = float((steps[edge].mean() + 0.3) / (steps[~edge].mean() + 0.3))
    # Порознь признаки врут: закат мягкий, а ночное небо «в квадратиках», хотя оба
    # снимка хорошие. Плохая картинка — и размытая, и пережатая сразу.
    if sharp < 3 or (sharp < 8 and blocks > 1.5):
        return f"размытая (резкость {sharp:.1f}, квадратики {blocks:.2f})"
    return ""


def pack(data: bytes, img: Image.Image) -> tuple:
    """Файл для Telegram: до 10 МБ и до 10000 точек по сумме сторон."""
    if img.format in ("JPEG", "PNG") and len(data) < 9_500_000 and sum(img.size) < 10_000:
        return data, "photo." + ("jpg" if img.format == "JPEG" else "png")
    flat = Image.new("RGB", img.size, "white")
    rgba = img.convert("RGBA")
    flat.paste(rgba, mask=rgba.getchannel("A"))
    flat.thumbnail((2560, 2560), Image.LANCZOS)
    out = io.BytesIO()
    flat.save(out, "JPEG", quality=92)
    return out.getvalue(), "photo.jpg"


def check(url: str) -> tuple:
    """(файл, имя, описание) или (None, "", причина отказа)."""
    if STUB_RE.search(url):
        return None, "", "заглушка или плашка издания"
    try:
        data = download(url)
        img = Image.open(io.BytesIO(data))
        img.load()
        bad = problem(img)
        if bad:
            return None, "", bad
        body, name = pack(data, img)
        return body, name, f"{img.width}×{img.height}"
    except (requests.RequestException, OSError, ValueError, SyntaxError,
            Image.DecompressionBombError) as e:
        return None, "", f"не открылась ({type(e).__name__})"


def choose(item: dict) -> tuple:
    """Лучшая картинка новости: (файл, имя, пояснение). Файла нет — (None, "", причина)."""
    feed = html.unescape(item.get("image", "") or "")
    reasons, tried = [], set()

    def attempt(urls):
        for url in urls:
            if not url or url in tried:
                continue
            tried.add(url)
            body, name, note = check(url)
            if body:
                return body, name, note
            reasons.append(note)
        return None

    # снимок из ленты обычно чище: без логотипов; страницу открываем, если он плох
    found = attempt([larger(feed), feed]) or attempt(page_images(item["link"], feed)[:5])
    if found:
        return found
    return None, "", "; ".join(dict.fromkeys(reasons)) or "картинки нет"
