"""Проверява наличността на всеки материал на страницата му в магазина.
availability: 'in' (налично) | 'order' (за поръчка) | 'out' (неналично); avail_raw пази оригиналния текст.
  python fetch_stock.py [--all] [--limit N]    (по подразбиране само непроверените)"""
import os, re, sys, json, html, time, sqlite3, threading, datetime, urllib.request, urllib.parse
from concurrent.futures import ThreadPoolExecutor

DATA = os.environ.get("DATA_DIR", "/data")
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36"
_lock, _last, _cache = threading.Lock(), {}, {}
LD = {"instock": "in", "limitedavailability": "in", "onlineonly": "in", "outofstock": "out", "soldout": "out", "discontinued": "out",
      "preorder": "order", "backorder": "order", "presale": "order"}

def get(u):
    host = urllib.parse.urlparse(u).hostname
    with _lock:
        w = _last.get(host, 0) + 0.3 - time.time()
        if w > 0: time.sleep(w)
        _last[host] = time.time()
    with urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": UA, "Accept-Language": "bg,en;q=0.8"}), timeout=25) as r:
        return r.read(4_000_000).decode("utf8", "ignore")

def page(base):
    if base not in _cache: _cache[base] = get(base)
    return _cache[base]

def from_text(t):
    t = html.unescape(re.sub(r"<[^>]+>", " ", t)); t = re.sub(r"\s+", " ", t).strip().lower()
    if re.search(r"изчерпан|няма наличност|неналичен|out of stock", t): return "out", t
    if re.search(r"поръч|заден ред|backorder|очаква|дни", t): return "order", t
    if re.search(r"налич|in stock", t): return "in", t
    return None, t

def ld_avail(b):
    for blob in re.findall(r'<script[^>]+ld\+json[^>]*>(.*?)</script>', b, re.S):
        try: j = json.loads(blob)
        except Exception: continue
        for o in (j if isinstance(j, list) else [j]):
            if isinstance(o, dict) and o.get("@type") == "Product":
                of = o.get("offers"); of = of[0] if isinstance(of, list) and of else of
                v = ((of or {}).get("availability") or "").rsplit("/", 1)[-1]
                if v.lower() in LD: return LD[v.lower()], v
    return None, None

def check(link):
    u = urllib.parse.urlparse(link); base = urllib.parse.urlunparse(u._replace(query="", fragment=""))
    b = page(base); q = dict(urllib.parse.parse_qsl(u.query))
    m = re.search(r'data-product_variations="([^"]+)"', b)
    if m and q:                                           # WooCommerce вариации (Avrora)
        for v in json.loads(html.unescape(m.group(1))):
            if all(v["attributes"].get(k) in (val, "") for k, val in q.items()):
                st, raw = from_text(v.get("availability_html") or "")
                if not v.get("is_in_stock") and st != "order": st = "out"
                if st: return st, raw[:80]
    if "paola-apologna" in u.netloc:
        mm = re.search(r"Наличност:</b>\s*<span>([^<]+)</span>", b)
        if mm:
            raw = html.unescape(mm.group(1)).strip(); st = from_text(raw)[0]
            if raw.lower().startswith("в наличност"): st = "in"
            elif st is None: st = "order"
            return st, raw
    st, raw = ld_avail(b)
    if st: return st, raw
    mm = re.search(r'<p class="stock[^"]*">([^<]+)', b)
    if mm: return from_text(mm.group(1))[0], mm.group(1).strip()[:80]
    return None, "няма данни"

def main():
    args = sys.argv[1:]
    db = sqlite3.connect(os.path.join(DATA, "stitchgrid.db"), timeout=60)
    cols = [r[1] for r in db.execute("PRAGMA table_info(materials)")]
    for c, t in (("availability", "TEXT"), ("avail_raw", "TEXT"), ("avail_at", "TEXT")):
        if c not in cols: db.execute(f"ALTER TABLE materials ADD COLUMN {c} {t}")
    db.commit()
    where = "link LIKE 'http%'" + ("" if "--all" in args else " AND availability IS NULL")
    rows = db.execute(f"SELECT id, link FROM materials WHERE {where} ORDER BY id").fetchall()
    if "--limit" in args: rows = rows[:int(args[args.index("--limit") + 1])]
    print(f"за проверка: {len(rows)}", flush=True)
    by_base = {}
    for i, l in rows: by_base.setdefault(urllib.parse.urlunparse(urllib.parse.urlparse(l)._replace(query="")), []).append((i, l))
    today, done, cnt = datetime.date.today().isoformat(), 0, {}
    def work(item):
        base, items = item; out = []
        for i, l in items:
            try: st, raw = check(l)
            except Exception as e: out.append((i, "ERR", f"грешка: {str(e)[:60]}")); continue   # при грешка пазим старата стойност
            out.append((i, st, raw))
        _cache.pop(base, None); return out
    with ThreadPoolExecutor(4) as ex:
        for res in ex.map(work, by_base.items()):
            for i, st, raw in res:
                if st == "ERR": cnt["грешки"] = cnt.get("грешки", 0) + 1; continue
                db.execute("UPDATE materials SET availability=?, avail_raw=?, avail_at=? WHERE id=?", (st, raw, today, i)); cnt[st] = cnt.get(st, 0) + 1
            db.commit(); done += 1
            if done % 50 == 0: print(f"{done}/{len(by_base)} страници · {cnt}", flush=True)
    print("готово:", cnt, flush=True)
    mk = os.environ.get("STOCK_MARKER")
    if mk:
        try:
            m = json.load(open(mk)); m["finished"] = datetime.datetime.now().strftime("%H:%M"); json.dump(m, open(mk, "w"))
        except Exception: pass

if __name__ == "__main__":
    main()
