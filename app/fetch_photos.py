import json
"""Тегли снимка на всеки материал от страницата на артикула в магазина и я прикача към материала.
Може да се пуска повторно: пропуска материали, които вече имат снимка или са били успешни.
  python fetch_photos.py [--limit N] [--retry] [--ids 1,2,3]"""
import os, re, sys, time, json, html, ipaddress, socket, sqlite3, threading, hashlib, urllib.request, urllib.parse
from concurrent.futures import ThreadPoolExecutor

DATA = os.environ.get("DATA_DIR", "/data")
PHOTOS = os.path.join(DATA, "photos")
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36"
MAX_IMG = 8 * 1024 * 1024
MAGIC = [(b"\xff\xd8\xff", "jpg"), (b"\x89PNG\r\n\x1a\n", "png"), (b"GIF8", "gif"), (b"RIFF", "webp")]
_locks, _last = {}, {}

def polite(host, gap=0.3):
    lock = _locks.setdefault(host, threading.Lock())
    with lock:
        wait = _last.get(host, 0) + gap - time.time()
        if wait > 0: time.sleep(wait)
        _last[host] = time.time()

def safe_url(u):
    p = urllib.parse.urlparse(u)
    if p.scheme not in ("http", "https") or not p.hostname: return False
    try:
        for fam, *_, sa in socket.getaddrinfo(p.hostname, None):
            ip = ipaddress.ip_address(sa[0])
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved: return False
    except Exception:
        return False
    return True

def get(u, maxlen):
    u = urllib.parse.quote(u, safe=":/?&=%#@+,;~!$'()*[]")   # напр. „™“ в пътя на снимката
    if not safe_url(u): raise ValueError("небезопасен адрес")
    polite(urllib.parse.urlparse(u).hostname)
    with urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": UA, "Accept-Language": "bg,en;q=0.8"}), timeout=25) as r:
        data = r.read(maxlen + 1)
        if len(data) > maxlen: raise ValueError("твърде голям файл")
        return data, r.headers.get("Content-Type", ""), r.geturl()

def image_url(page_html, base):
    m = re.search(r'<meta[^>]+property=["\']og:image(?::secure_url)?["\'][^>]+content=["\']([^"\']+)', page_html) or \
        re.search(r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:image', page_html)
    if m: return urllib.parse.urljoin(base, html.unescape(m.group(1)))
    for blob in re.findall(r'<script[^>]+application/ld\+json[^>]*>(.*?)</script>', page_html, re.S) + [page_html]:
        m = re.search(r'"image"\s*:\s*(?:\[\s*)?"([^"]+)"', blob)
        if m:
            try: v = json.loads('"' + m.group(1) + '"')   # декодира \\u2122 и \\/
            except Exception: v = m.group(1).replace("\\/", "/")
            return urllib.parse.urljoin(base, v)
    return None

def fetch_one(page):
    data, ctype, final = get(page, 3_000_000)
    img = image_url(data.decode("utf8", "ignore"), final)
    if not img: raise LookupError("няма снимка на страницата")
    blob, ctype, _ = get(img, MAX_IMG)
    ext = next((e for sig, e in MAGIC if blob.startswith(sig)), None)
    if ext == "webp" and blob[8:12] != b"WEBP": ext = None
    if not ext or len(blob) < 1500: raise ValueError("не е изображение")
    return blob, ext, img

def main():
    args = sys.argv[1:]
    limit = int(args[args.index("--limit") + 1]) if "--limit" in args else None
    ids = {int(x) for x in args[args.index("--ids") + 1].split(",")} if "--ids" in args else None
    retry = "--retry" in args
    os.makedirs(PHOTOS, exist_ok=True)
    db = sqlite3.connect(os.path.join(DATA, "stitchgrid.db"), timeout=60)
    db.execute("PRAGMA foreign_keys=ON")
    rows = db.execute("""SELECT m.id, m.link, COALESCE(s.name,'') FROM materials m LEFT JOIN shops s ON s.id=m.shop_id
        WHERE m.link LIKE 'http%' AND NOT EXISTS (SELECT 1 FROM photos p WHERE p.material_id=m.id)
        AND (? OR NOT EXISTS (SELECT 1 FROM photo_fetch f WHERE f.material_id=m.id)) ORDER BY m.id""", (1 if retry else 0,)).fetchall()
    if ids: rows = [r for r in rows if r[0] in ids]
    if limit: rows = rows[:limit]
    by_page = {}
    for mid, link, shop in rows: by_page.setdefault(link, []).append((mid, shop))
    print(f"материали: {len(rows)} | различни страници: {len(by_page)}", flush=True)
    done = ok = 0
    lock = threading.Lock()

    def work(item):
        page, mats = item
        try: res = fetch_one(page)
        except Exception as e: res = e
        return page, mats, res

    with ThreadPoolExecutor(4) as ex:
        for page, mats, res in ex.map(work, by_page.items()):
            with lock:
                for mid, shop in mats:
                    if isinstance(res, Exception):
                        db.execute("INSERT OR REPLACE INTO photo_fetch(material_id,status,detail) VALUES(?,?,?)", (mid, "error", f"{type(res).__name__}: {res}"[:200]))
                    else:
                        blob, ext, img = res
                        name = f"mat_{mid}_{hashlib.sha1(blob).hexdigest()[:8]}.{ext}"
                        with open(os.path.join(PHOTOS, name), "wb") as f: f.write(blob)
                        db.execute("INSERT INTO photos(filename,caption,material_id) VALUES(?,?,?)", (name, shop or None, mid))
                        db.execute("INSERT OR REPLACE INTO photo_fetch(material_id,status,detail) VALUES(?,?,?)", (mid, "ok", img[:200]))
                        ok += 1
                done += 1
                db.commit()    # кратки транзакции: приложението не бива да чака заключена база
                if done % 25 == 0 or done == len(by_page):
                    print(f"{done}/{len(by_page)} страници · снимки: {ok}", flush=True)
    db.commit()
    print("готово. успешни:", ok, "| грешки:", db.execute("SELECT COUNT(*) FROM photo_fetch WHERE status='error'").fetchone()[0], flush=True)

if __name__ == "__main__":
    main()
