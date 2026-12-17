"""Допълва каталога с артикули на Paola Apologna (Miyuki) за кодовете, които вече са в базата: други размери и форми.
Само налични артикули; пропуска вече известните (по линк).
  python find_paola.py            # само показва
  python find_paola.py --apply    # записва (бележка „🆕 Добавено автоматично“, source='search')
  python find_paola.py --apply --with-out   # добавя и изчерпаните (availability='out')"""
import os, re, sys, sqlite3, datetime
import find_forms as ff

DATA = os.environ.get("DATA_DIR", "/data")
NOTE = "🆕 Добавено автоматично (Paola Apologna, търсене по код)"
# категория в адреса -> (размер/тип в каталога, форма, бройки в опаковка 5 г)
CATS = {"kr-gli-11-0": ("11/0 (2 mm)", None, 935), "kr-gli-8-0": ("8/0 (3 mm)", None, 330), "kr-gli-6-0": ("6/0 (4 mm)", None, 102),
        "kub-62777561": ("Куб 1.8 мм", "Куб", 710), "long-magatama": ("Long Magatama 4x7 mm", None, 68),
        "kapki": ("Капка 3.4 mm", None, 54), "tr-bichki-2024797037": ("Тръбичка (bugle)", "Тръбичка", 260)}

def code_key(c):
    m = re.match(r"^\s*(\d+)\s*([A-Za-z]{0,3})\s*$", c or "")
    return (m.group(1).lstrip("0") or "0", m.group(2).upper()) if m else None

def tile_code(t):
    name = re.sub(r"\s*/\s*[\d,.]+\s*(?:гр|g|gr)\.?\s*$", "", t["name"].strip())
    name = re.sub(r"[\s-]*[\d,.]+\s*(?:g|gr|гр)\.?\s*$", "", name, flags=re.I).strip(" -")
    m = re.search(r"(?:^|\s)(\d{1,4}[A-Za-z]{0,3})$", name)
    return code_key(m.group(1)) if m else None

def main():
    apply_, with_out = "--apply" in sys.argv, "--with-out" in sys.argv
    db = sqlite3.connect(os.path.join(DATA, "stitchgrid.db"), timeout=60); db.row_factory = sqlite3.Row
    known = {u.split("?")[0] for (u,) in db.execute("SELECT link FROM materials WHERE link IS NOT NULL")}
    shop = db.execute("SELECT id FROM shops WHERE name='Paola Apologna'").fetchone()["id"]
    codes = {}
    for r in db.execute("SELECT code, color, color_id FROM materials WHERE category='seed bead' AND brand='Miyuki' ORDER BY id"):
        k = code_key(r["code"])
        if k: codes.setdefault(k, (r["code"], r["color"], r["color_id"]))
    print("кодове в базата:", len(codes))
    today, new, skipped = datetime.date.today().isoformat(), [], {"вече има": 0, "няма наличност": 0, "друг код": 0, "друга форма": 0}
    for url, t in ff.paola_crawl().items():
        k = tile_code(t) or (code_key(t["code"]) if t.get("code") else None)
        if k not in codes: skipped["друг код"] += 1; continue
        parts = url.split("/"); cat = CATS.get(parts[5]) if len(parts) > 5 else None
        if not cat: skipped["друга форма"] += 1; continue
        if url in known: skipped["вече има"] += 1; continue
        if not t["stock"] and not with_out: skipped["няма наличност"] += 1; continue
        if t["price"] is None: continue
        new.append((codes[k], cat, t, url))
    for (code, color, cid), (size, shape, qty), t, url in sorted(new, key=lambda x: (x[0][0], x[1][0])):
        print(f"  Miyuki {code:<6} {size:<22} {t['price']:>5} €  {'' if t['stock'] else '[няма] '}{t['name'][:55]}")
        if apply_:
            db.execute("""INSERT INTO materials(category,brand,code,color,color_id,shape,size,shop_id,pack_price,pack_qty,link,checked_on,availability,avail_raw,avail_at,notes,source)
                VALUES('seed bead','Miyuki',?,?,?,?,?,?,?,?,?,?,?,?,?,?,'search')""",
                (code, color, cid, shape, size, shop, t["price"], qty, url, today, "in" if t["stock"] else "out", "InStock" if t["stock"] else "OutOfStock", today, NOTE))
    if apply_: db.commit()
    print(f"\nнови: {len(new)} | пропуснати: {skipped}" + ("  (записани)" if apply_ else "  (само преглед; --apply за запис)"))

if __name__ == "__main__": main()
