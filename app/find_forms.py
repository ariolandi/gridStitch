"""Търси в магазините други налични ФОРМИ мъниста (Miyuki) по кода на цвета и ги добавя като нови оферти.
Без Tila / Half Tila. Пропуска артикули, които вече са в базата (по линк) и тези без наличност.
  python find_forms.py            # само показва какво е намерено
  python find_forms.py --apply    # записва в базата (бележка „🆕 Добавено автоматично“, source='search')
  python find_forms.py --codes 001,1013   # само за тези кодове"""
import os, re, sys, json, html, time, sqlite3, threading, datetime, urllib.request, urllib.parse
from concurrent.futures import ThreadPoolExecutor

DATA = os.environ.get("DATA_DIR", "/data")
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36"
EXCLUDE = re.compile(r"tila|тила|bugles?\s*\\?#\s*1\b|mbg-1-", re.I)   # без Tila и Bugle #1
FORMS = [  # (ключова дума в заглавието, име на формата)
    ("magatama", "Magatama"), ("twist", "Twist"), ("bugle", "Bugle"), ("triangle", "Triangle"), ("cube", "Cube"), ("drop", "Drop"),
    ("fringe", "Fringe"), ("hex", "Hex cut"), ("cut", "Cut"), ("dagger", "Dagger"), ("flat", "Flat"), ("square", "Square"),
    ("spacer", "Spacer"), ("round", "Round"), ("rocaille", "Round"), ("seed", "Round")]
_lock, _last = threading.Lock(), {}
NOTE = "🆕 Добавено автоматично (търсене по код)"

def get(u):
    host = urllib.parse.urlparse(u).hostname
    with _lock:
        w = _last.get(host, 0) + 0.4 - time.time()
        if w > 0: time.sleep(w)
        _last[host] = time.time()
    with urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": UA, "Accept-Language": "bg,en;q=0.8"}), timeout=25) as r:
        return r.read(3_000_000).decode("utf8", "ignore")

def norm_code(code):
    m = re.match(r"\s*(\d+)", code or "")
    return m.group(1).lstrip("0") or "0" if m else None

# ---------- DecoMix ----------
SLUG = re.compile(r"^/(m[a-z]{1,3})-(?:(\d{1,2})-)?(\d{4})([a-z]*)-[^/]*\.html$")
def decomix_candidates(code_n):
    q = code_n.zfill(4)
    page = get("https://www.decomixbg.com/search.php?search=" + q)
    out = []
    for h in dict.fromkeys(re.findall(r'href=["\'](/[^"\']+\.html)["\']', page)):
        m = SLUG.match(h)
        if m and m.group(3).lstrip("0") == code_n and not m.group(4) and m.group(1) not in ("mix",):   # без суфикс = без вариант на покритие
            out.append("https://www.decomixbg.com" + h)
    return out

def decomix_product(url):
    page = get(url)
    for blob in re.findall(r'<script[^>]+ld\+json[^>]*>(.*?)</script>', page, re.S):
        try: j = json.loads(blob)
        except Exception: continue
        for o in (j if isinstance(j, list) else [j]):
            if o.get("@type") == "Product":
                off = (o.get("offers") or [{}]); off = off[0] if isinstance(off, list) else off
                return {"name": html.unescape(o.get("name", "")), "price": float(off.get("price")) if off.get("price") else None,
                        "cur": off.get("priceCurrency"), "stock": "InStock" in (off.get("availability") or ""), "image": (o.get("image") or [None])[0] if isinstance(o.get("image"), list) else o.get("image")}
    return None

def parse_form(name):
    t = re.sub(r"^\s*M[A-Z]{1,3}-\S+\s*", "", name)             # без SKU
    low = t.lower()
    form = next((f for k, f in FORMS if k in low), None)
    mm = re.search(r"(\d+(?:[.,]\d+)?\s*[x*×]\s*\d+(?:[.,]\d+)?\s*(?:mm)?|\d+(?:[.,]\d+)?\s*mm|\b\d{1,2}/0\b|#\s*\d+[^ ]*(?:\s*-\s*\d[^ ]*)?)", t, re.I)
    size = mm.group(1).replace("*", "x").strip() if mm else ""
    qty = re.search(r"~\s*(\d+)\s*бр", t)
    return form, size, int(qty.group(1)) if qty else None


# ---------- Paola Apologna ----------
PA = "https://www.paola-apologna.com/sitni-manista/miyuki"
PA_SKIP = re.compile(r"tila|delika|cmec|mix|raznoobrazni", re.I)       # без Tila, Delica (друг бранд/кодове) и миксове
PA_FORM = {"kapki": "Капка", "kub": "Куб", "long-magatama": "Long Magatama", "spacer-beads-bg": "Spacer", "tr-bichki": "Тръбичка", "kr-gli": "Кръгло"}

def pa_tiles(page):
    out = []
    for blk in page.split('<div class="product-layout')[1:]:
        m = re.search(r'<div class="name"><a href="([^"]+)">([^<]+)</a>', blk)
        if not m: continue
        url, name = m.group(1).split("?")[0], html.unescape(m.group(2)).strip()
        price = re.search(r'class="price-normal">\s*([\d.,]+)\s*€', blk)
        desc = re.search(r'около\s+(\d+)\s*бр', blk)
        code = re.search(r'(\d+[A-Za-z]{0,3})\s*/\s*[\d,.]+\s*гр', name)
        out.append({"url": url, "name": name, "price": float(price.group(1).replace(",", ".")) if price else None,
                    "qty": int(desc.group(1)) if desc else None, "code": code.group(1) if code else None,
                    "stock": "out-of-stock" not in blk.split("<div")[0] and 'class="product-label' not in blk.split('<div class="caption">')[0] or "Изчерпан" not in blk.split('<div class="caption">')[0]})
    return out

def pa_label(name):
    m = re.match(r"^(.*?\d[\d,.]*(?:\s*[xх×*]\s*[\d,.]+)?\s*(?:мм|mm)?)", name)
    return (m.group(1) if m else " ".join(name.split()[:3])).replace(",", ".").strip()

def paola_crawl():
    seen, queue, products = set(), [PA], {}
    while queue:
        u = queue.pop()
        if u in seen or PA_SKIP.search(u): continue
        seen.add(u)
        for pg in range(1, 9):
            try: page = get(f"{u}?limit=100&page={pg}")
            except Exception: break
            tiles = [t for t in pa_tiles(page) if t["url"] not in products]
            for t in tiles: products[t["url"]] = t
            if pg == 1:
                for l in dict.fromkeys(re.findall(r'href="(https://www\.paola-apologna\.com/sitni-manista/miyuki/[^"?#]+)"', page)):
                    if l not in seen and l not in products and not PA_SKIP.search(l) and len(l.split("/")) <= 8: queue.append(l)
            if len(tiles) < 5: break
    print(f"Paola: обходени страници {len(seen)}, артикули {len(products)}", flush=True)
    return products

def main():
    args = sys.argv[1:]
    apply_ = "--apply" in args
    only = set(args[args.index("--codes") + 1].split(",")) if "--codes" in args else None
    db = sqlite3.connect(os.path.join(DATA, "stitchgrid.db"), timeout=60); db.row_factory = sqlite3.Row
    known = {u.split("?")[0] for (u,) in db.execute("SELECT link FROM materials WHERE link IS NOT NULL")}
    shop = db.execute("SELECT id FROM shops WHERE name='DecoMix'").fetchone()["id"]
    codes = {}   # нормализиран номер -> (код в базата, цвят, color_id)
    for r in db.execute("SELECT code, color, color_id FROM materials WHERE category='seed bead' AND brand='Miyuki' ORDER BY id"):
        n = norm_code(r["code"])
        if n and (not only or r["code"] in only or n in only): codes.setdefault(n, (r["code"], r["color"], r["color_id"]))
    print(f"Miyuki кодове за търсене: {len(codes)}", flush=True)
    found, skipped = [], {"вече има": 0, "няма наличност": 0, "Tila": 0, "неразпозната форма": 0, "друго": 0}
    cands = {}
    with ThreadPoolExecutor(3) as ex:
        for n, urls in zip(codes, ex.map(lambda n: _safe(decomix_candidates, n), codes)):
            for u in urls or []: cands.setdefault(u, n)
    print(f"кандидат-артикули в DecoMix: {len(cands)}", flush=True)
    todo = [(u, n) for u, n in cands.items() if u not in known]
    skipped["вече има"] = len(cands) - len(todo)
    with ThreadPoolExecutor(3) as ex:
        results = list(ex.map(lambda un: (un, _safe(decomix_product, un[0])), todo))
    for (u, n), p in results:
        code, color, cid = codes[n]
        if not p: skipped["друго"] += 1; continue
        if EXCLUDE.search(p["name"]): skipped["Tila"] += 1; continue
        if not p["stock"]: skipped["няма наличност"] += 1; continue
        form, size, qty = parse_form(p["name"])
        if not form or p["cur"] != "EUR" or p["price"] is None: skipped["неразпозната форма"] += 1; continue
        label = "Тръбичка (bugle)" if form.lower() == "bugle" else f"{form} {size}".strip()   # тръбичките са един вид/размер в каталога
        found.append({"code": code, "color": color, "color_id": cid, "form": form, "size": label, "price": p["price"], "qty": qty, "url": u, "name": p["name"], "shop": shop})
    pa_shop = db.execute("SELECT id FROM shops WHERE name='Paola Apologna'").fetchone()["id"]
    by_url = {u.split("?")[0]: p for u, p in db.execute("SELECT link, pack_price FROM materials WHERE link LIKE '%paola-apologna%'")}
    same = diff = 0
    for url, t in paola_crawl().items():
        if url in by_url and t["price"] is not None and by_url[url] is not None:
            same += abs(by_url[url] - t["price"]) < 0.015; diff += abs(by_url[url] - t["price"]) >= 0.015
        n = norm_code(t["code"]) if t["code"] and t["code"].isdigit() else None
        if url in known: skipped["вече има"] += 1; continue
        if n not in codes: continue
        if EXCLUDE.search(t["name"]): skipped["Tila"] += 1; continue
        if not t["stock"]: skipped["няма наличност"] += 1; continue
        if t["price"] is None: skipped["неразпозната форма"] += 1; continue
        seg = url.split("/")[5] if len(url.split("/")) > 5 else ""
        form = next((v for k, v in PA_FORM.items() if seg.startswith(k)), None)
        if not form: skipped["неразпозната форма"] += 1; continue
        code, color, cid = codes[n]
        found.append({"code": code, "color": color, "color_id": cid, "form": form, "size": pa_label(t["name"]), "price": t["price"], "qty": t["qty"], "url": url, "name": t["name"], "shop": pa_shop})
    print(f"Paola цени: съвпадат {same}, различават се {diff} (при вече известни артикули)", flush=True)
    for f in found: print(f"  Miyuki {f['code']:<10} {f['size']:<28} {f['price']:>5} € {str(f['qty'] or '—'):>5} бр.  {f['name'][:60]}")
    print("\nНамерени нови форми:", len(found), "| пропуснати:", skipped, flush=True)
    if apply_ and found:
        today = datetime.date.today().isoformat()
        for f in found:
            db.execute("""INSERT INTO materials(category,brand,code,color,color_id,shape,size,shop_id,pack_price,pack_qty,link,checked_on,notes,source)
                          VALUES('seed bead','Miyuki',?,?,?,?,?,?,?,?,?,?,?,'search')""",
                       (f["code"], f["color"], f["color_id"], f["form"], f["size"], f["shop"], f["price"], f["qty"], f["url"], today, NOTE))
        db.commit(); print("записани в базата:", len(found), flush=True)

def _safe(fn, *a):
    try: return fn(*a)
    except Exception as e: return None

if __name__ == "__main__":
    main()
