import re
"""Import the price sheet (exported as .xlsx) into the DB. Re-runnable: replaces
previously imported materials (source='import') but keeps hand-added ones."""
import openpyxl

def _grid(ws):
    """Rows as lists of (value, link), with merged cells expanded."""
    rows = [[(c.value, c.hyperlink.target if c.hyperlink else None) for c in r] for r in ws.iter_rows()]
    rows = [r + [(None, None)] * (14 - len(r)) for r in rows]
    for mr in ws.merged_cells.ranges:
        v = rows[mr.min_row - 1][mr.min_col - 1]
        for r in range(mr.min_row, mr.max_row + 1):
            for c in range(mr.min_col, mr.max_col + 1):
                rows[r - 1][c - 1] = v
    return rows

def _s(x):
    if x is None: return None
    x = str(x).strip().lstrip("'")
    return x or None

def _n(x):
    try: return float(x)
    except (TypeError, ValueError): return None

def _date(v):
    v = v[0] if isinstance(v, tuple) else v
    if hasattr(v, "strftime"): return v.strftime("%Y-%m-%d")
    s = _s(v)
    if s and s.count(".") == 2:
        d, m, y = s.split("."); return f"{y}-{m}-{d}"
    return s

def run(db, path):
    wb = openpyxl.load_workbook(path)  # formulas not needed: unit price is computed
    names = {n.strip(): n for n in wb.sheetnames}
    db.execute("DELETE FROM materials WHERE source='import'")
    counts = {}

    def shop_id(name, **kw):
        name = _s(name)
        if not name: return None
        r = db.execute("SELECT id FROM shops WHERE name=?", (name,)).fetchone()
        if r: return r[0]
        return db.execute("INSERT INTO shops(name) VALUES(?)", (name,)).lastrowid

    def link(cell):
        v, l = cell
        return l or (_s(v) if _s(v) and str(v).startswith("http") else None)

    def add(cat, kind, brand, code, color, shape, size, shop, price, qty, lnk, origin, checked, note):
        if re.search(r"gemduo", f"{size} {lnk} {shape}", re.I): brand = "Matubo"   # GemDuo е на Matubo, не на Preciosa
        db.execute("""INSERT INTO materials(category,kind,brand,code,color,shape,size,shop_id,
            pack_price,pack_qty,link,origin,checked_on,notes,source) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,'import')""",
            (cat, kind, brand, code, color, shape, size, shop_id(shop), price, qty, lnk, origin, checked, note))
        counts[cat] = counts.get(cat, 0) + 1

    if "Магазини" in names:
        for r in _grid(wb[names["Магазини"]])[1:]:
            v = [_s(c[0]) for c in r[:7]]
            if not v[0]: continue
            ex = db.execute("SELECT id FROM shops WHERE name=?", (v[0],)).fetchone()
            vals = (v[1], v[2], v[3], v[4], v[5], v[6])
            if ex: db.execute("UPDATE shops SET website=?,country=?,region=?,offers=?,status=?,notes=? WHERE id=?", vals + (ex[0],))
            else: db.execute("INSERT INTO shops(website,country,region,offers,status,notes,name) VALUES(?,?,?,?,?,?,?)", vals + (v[0],))

    if "Каталог" in names:
        for r in _grid(wb[names["Каталог"]])[1:]:
            if not (_s(r[0][0]) or _s(r[3][0])) or not _s(r[4][0]): continue
            add("seed bead", None, _s(r[1][0]), _s(r[2][0]), _s(r[0][0]), None, _s(r[3][0]), r[4][0],
                _n(r[5][0]), _n(r[6][0]), link(r[8]), None, _date(r[9]), _s(r[10][0]))
    if "Сравнение на камъни" in names:
        for r in _grid(wb[names["Сравнение на камъни"]])[2:]:
            if not _s(r[0][0]) or not _s(r[4][0]): continue
            add("stone", _s(r[0][0]), None, None, _s(r[1][0]), _s(r[2][0]), _s(r[3][0]), r[4][0],
                _n(r[7][0]), _n(r[8][0]), link(r[5]), _s(r[6][0]), None, _s(r[10][0]))
    if "Перли и стоманени елементи" in names:
        for r in _grid(wb[names["Перли и стоманени елементи"]])[2:]:
            if not _s(r[0][0]) or not _s(r[4][0]): continue
            cat = "pearl" if "Перл" in str(r[0][0]) else "steel"
            add(cat, _s(r[1][0]), None, None, _s(r[3][0]), None, _s(r[2][0]), r[4][0],
                _n(r[7][0]), _n(r[8][0]), link(r[5]), _s(r[6][0]), None, _s(r[10][0]))
    if "Зодии и камъни" in names:
        db.execute("DELETE FROM zodiac_stones")
        n = 0
        for r in _grid(wb[names["Зодии и камъни"]])[2:]:
            if not _s(r[3][0]): continue
            db.execute("INSERT INTO zodiac_stones(sign,color,kind,stone,harmonizing,metal) VALUES(?,?,?,?,?,?)",
                       tuple(_s(r[i][0]) for i in range(6)))
            n += 1
        counts["zodiac"] = n
    return counts
