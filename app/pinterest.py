"""Извлича изображения от публичен Pinterest линк (пин или борд) без вход в акаунт."""
import re, html, urllib.request, urllib.parse
from concurrent.futures import ThreadPoolExecutor

UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36"
IMG = re.compile(r'https://i\.pinimg\.com/(236x|170x|474x|736x|originals)/([0-9a-f]{2}/[0-9a-f]{2}/[0-9a-f]{2}/[0-9a-f]{32})\.(jpg|jpeg|png|webp|gif)')
MAX_ITEMS = 120

def _get(url, binary=False):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "en"})
    with urllib.request.urlopen(req, timeout=25) as r:
        data = r.read()
        return (data, r.geturl()) if binary else (data.decode("utf8", "ignore"), r.geturl())

def valid(url):
    p = urllib.parse.urlparse(url.strip())
    host = (p.hostname or "").lower()
    return p.scheme in ("http", "https") and (host == "pin.it" or host == "pinterest.com" or host.endswith(".pinterest.com") or ".pinterest." in host)

def find_images(url):
    """-> list of (hash, image_url, title) в реда на появяване."""
    page, final = _get(url)
    is_pin = "/pin/" in final
    found, seen = [], set()

    def add(m):
        h = m.group(2).replace("/", "")
        if h not in seen:
            seen.add(h); found.append((h, f"https://i.pinimg.com/736x/{m.group(2)}.{m.group(3)}", m.group(0)))

    if is_pin:
        og = re.search(r'<meta[^>]+property="og:image"[^>]+content="([^"]+)"', page) or \
             re.search(r'<meta[^>]+content="([^"]+)"[^>]+property="og:image"', page)
        m = IMG.search(og.group(1)) if og else None
        if m: add(m)
        elif (m := IMG.search(page)): add(m)
    else:
        for m in IMG.finditer(page):
            add(m)
    t = re.search(r'<title>([^<]*)</title>', page)
    title = html.unescape(t.group(1)).strip() if t else ""
    return [(h, u, fb) for h, u, fb in found[:MAX_ITEMS]], final, title

def download(item):
    h, url, fallback = item
    for u in (url, fallback.replace("236x", "474x")):
        try:
            data, _ = _get(u, binary=True)
            if len(data) > 1000: return h, u.rsplit(".", 1)[1], data
        except Exception:
            continue
    return None

def fetch_all(items):
    with ThreadPoolExecutor(8) as ex:
        return [r for r in ex.map(download, items) if r]
