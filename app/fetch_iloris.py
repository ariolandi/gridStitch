"""Добавя в каталога камъни и кабошони от Iloris (shop_id по име), които още ги няма (по линк).
  python fetch_iloris.py [--dry]
Категории: кабошони (223-226) и камъни, за които липсват продукти в нужния за зодиите цвят."""
import os, re, sys, json, html, time, sqlite3, urllib.request, datetime

DATA = os.environ.get("DATA_DIR", "/data")
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36"
BASE = "https://iloris.net"
CATS = [("кабошон", "223/kaboshoni-ovalni"), ("кабошон", "224/kaboshoni-kragli"), ("кабошон", "225/kaboshoni-fasetirani"), ("кабошон", "226/kaboshoni-s-razlichna-forma"),
        (None, "111/karneol"), (None, "151/topaz"), (None, "205/slanchev-kamak"), (None, "54/tigrovo-oko"), (None, "58/opal"), (None, "61/labradorit"), (None, "57/lunen-kamak")]
COLORS = [(r"червен\w*", "Червено"), (r"оранжев\w*", "Оранжево"), (r"жълт\w*|златист\w*", "Жълто"), (r"зелен\w*", "Зелено"), (r"син(?:ь?о|я|ят|ята|ьо|ьото|ия|ие)?|светлосин\w*|тъмносин\w*", "Синьо"),
          (r"лилав\w*|виолет\w*", "Лилаво"), (r"розов\w*", "Розово"), (r"бял\w*|прозрачн\w*", "Бяло / прозрачно"), (r"черен|черн\w*", "Черно"), (r"сив\w*", "Сиво"), (r"кафяв\w*", "Кафяво")]

def get(u):
    time.sleep(0.4)
    with urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": UA, "Accept-Language": "bg"}), timeout=40) as r:
        return r.read(6_000_000).decode("utf8", "ignore")

P = re.compile(r'"params":\{"id":(\d+),"name":"((?:[^"\\]|\\.)*)","url":"((?:[^"\\]|\\.)*)","img":"[^"]*","currency":"(\w+)","price":"([\d.]+)","promo":"([\d.]+)".*?"inventory":\{"variations":(?:true|false),"stock":(true|false)')

def listing(cat):
    seen, page = {}, 1
    while page <= 30:
        try: t = get(f"{BASE}/category/{cat}.html" + (f"?page={page}" if page > 1 else ""))
        except urllib.error.HTTPError as e:
            if page > 1: break
            print("пропусната категория", cat, e.code); return []
        new = 0
        for pid, name, url, cur, price, promo, stock in P.findall(t):
            if pid in seen: continue
            new += 1
            seen[pid] = dict(name=json.loads(f'"{name}"'), url=url.replace("\\/", "/"), price=float(promo) if float(promo) else float(price), stock=stock == "true")
        if not new: break
        page += 1
    return list(seen.values())

def main():
    dry = "--dry" in sys.argv
    db = sqlite3.connect(os.path.join(DATA, "stitchgrid.db"), timeout=60)
    shop = db.execute("SELECT id FROM shops WHERE name='Iloris'").fetchone()[0]
    kinds = sorted([r[0] for r in db.execute("SELECT DISTINCT kind FROM materials WHERE category='stone' AND kind IS NOT NULL AND kind NOT LIKE 'Микс%'")], key=lambda k: -len(k))
    kmap = {}
    for k in kinds:
        kmap[k.lower()] = k
        m = re.match(r".*\((.+)\)", k)
        if m: kmap[m.group(1).lower()] = k
    kmap.update({"лапис лазули": "Лапис лазули (лазурит)", "лазурит": "Лапис лазули (лазурит)", "слънчев": "Слънчев камък", "тигров": "Тигрово око", "лунен": "Лунен камък"})
    usual = {}
    for k, c, n in db.execute("SELECT kind,color,COUNT(*) FROM materials WHERE category='stone' AND color NOT IN ('Многоцветно') GROUP BY 1,2 ORDER BY 3"): usual[k] = c
    existing = {r[0] for r in db.execute("SELECT link FROM materials WHERE link IS NOT NULL")}
    today, added, skipped = datetime.date.today().isoformat(), 0, []
    for shape, cat in CATS:
        for p in listing(cat):
            if p["url"] in existing: continue
            low = p["name"].lower()
            kind = next((v for k, v in sorted(kmap.items(), key=lambda kv: -len(kv[0])) if k in low), None)
            if not kind and re.search(r"стъкл|синтетич|кристал", low): kind = None
            if not kind: skipped.append(p["name"]); continue
            color = next((c for rx, c in COLORS if re.search(r"(?<![\w])(?:%s)(?![\w])" % rx, re.sub(r"в цвят \w+", "", low))), None)
            if not color: color = usual.get(kind)   # типичен цвят за камъка според каталога
            if not color: skipped.append(p["name"] + " (без цвят)"); continue
            size = (re.search(r"(\d+(?:[.,]\d+)?(?:\s?[x×х]\s?\d+(?:[.,]\d+)?)*)\s*(?:мм|mm)", low) or [None, None])[1]
            origin = "синтетичен" if re.search(r"синтетич|стъкл", low) else "естествен"
            shp = shape or ("фасетирано" if re.search(r"фасет", low) else "гладко")
            qty = (re.search(r"(\d+)\s*(?:бр|брой)\b", low) or [None, 1])[1]
            row = ("stone", kind, color, shp if not shape else "кабошон", size and size.replace(",", ".").replace("х", "x"), shop, p["price"], float(qty), p["url"], origin, today,
                   "Добавено от Iloris (търсене)", "iloris", "in" if p["stock"] else "out")
            if not dry:
                db.execute("INSERT INTO materials(category,kind,color,shape,size,shop_id,pack_price,pack_qty,link,origin,checked_on,notes,source,availability) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)", row)
            existing.add(p["url"]); added += 1
    db.commit()
    print("добавени:", added, "| пропуснати:", len(skipped))
    for s in skipped[:40]: print("  -", s)

if __name__ == "__main__": main()
