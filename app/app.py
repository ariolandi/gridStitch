import hashlib
import re
import os, sqlite3, uuid, glob, json, sys, subprocess, datetime, threading
from urllib.parse import urlparse, urlencode, quote, parse_qs
from markupsafe import Markup, escape
from flask import Flask, g, render_template, request, redirect, url_for, send_from_directory, flash, abort
import importer, pinterest, equivalents, fullbackup
from stones_info import lore

DATA = os.environ.get("DATA_DIR", "/data")
PHOTOS = os.path.join(DATA, "photos")
os.makedirs(PHOTOS, exist_ok=True)
app = Flask(__name__)
app.secret_key = "dev"
app.config["MAX_CONTENT_LENGTH"] = 64 * 1024 * 1024
CATS = ["seed bead", "stone", "pearl", "steel", "wire"]
CAT_BG = {"seed bead": "мъниста", "stone": "камък", "pearl": "перла", "steel": "стоманен елемент", "wire": "тел", "zodiac": "зодии"}
app.jinja_env.filters["bg"] = lambda c: CAT_BG.get(c, c)
RAINBOW = "conic-gradient(#e53935,#fb8c00,#fdd835,#43a047,#1e88e5,#8e24aa,#e53935)"
def bgcss(h):
    if h == "multi": return Markup("background:" + RAINBOW)
    return Markup("background:" + str(escape(h))) if h else Markup("")
app.jinja_env.filters["bgcss"] = bgcss
app.jinja_env.filters["lore"] = lore
FACETS = {
    "seed bead": [("size", "Размер / тип"), ("color", "Цвят"), ("shop", "Магазин"), ("brand", "Бранд")],
    "stone": [("kind", "Камък"), ("color", "Цвят"), ("shop", "Магазин"), ("shape", "Форма"), ("size", "Размер (мм)"), ("origin", "Произход")],
    "pearl": [("kind", "Тип"), ("color", "Цвят"), ("shop", "Магазин"), ("size", "Размер (мм)"), ("origin", "Материал")],
    "steel": [("kind", "Тип"), ("color", "Цвят / метал"), ("shop", "Магазин"), ("size", "Размер (мм)"), ("origin", "Материал")],
    "wire": [("kind", "Тип"), ("color", "Цвят / метал"), ("shop", "Магазин"), ("size", "Дебелина (мм)"), ("origin", "Материал")]}   # първият е типът (винаги разгънат), вторият е цветът
NONE = "∅"
CHIP_PARAMS = {"color", "size", "shape"}

def active_filters(args, facets, base):
    out = []
    for f in facets:
        for o in f["options"]:
            if o["checked"]:
                pairs = [(k, v) for k in args.keys() for v in args.getlist(k) if not (k == f["param"] and v == o["value"])]
                out.append({"label": f["label"], "value": o["label"], "hex": o["hex"], "url": base + ("?" + urlencode(pairs) if pairs else "")})
    return out

AV_LABEL = {"in": "налично", "order": "за поръчка", "out": "неналично"}
app.jinja_env.globals["AV"] = AV_LABEL

# ---- дневно обновяване на наличностите по магазини: при първото отваряне за деня ----
_refresh_lock = threading.Lock()
def _marker_path(): return os.path.join(DATA, "stock_refresh.json")
def _read_marker():
    try: return json.load(open(_marker_path()))
    except Exception: return {}
def maybe_refresh_stock():
    today = datetime.date.today().isoformat()
    with _refresh_lock:
        m = _read_marker()
        if m.get("date") == today: return
        if m.get("started") and not m.get("finished") and m.get("date") != today:
            pass   # вчерашен незавършен опит (напр. рестарт на контейнера) — започваме наново
        json.dump({"date": today, "started": datetime.datetime.now().strftime("%H:%M")}, open(_marker_path(), "w"))
        args = os.environ.get("STOCK_REFRESH_ARGS", "--all").split()
        subprocess.Popen([sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "fetch_stock.py")] + args,
                         stdout=open(os.path.join(DATA, "stock_refresh.log"), "w"), stderr=subprocess.STDOUT,
                         env={**os.environ, "STOCK_MARKER": _marker_path()}, start_new_session=True)

@app.before_request
def _daily_stock():
    if request.method == "GET" and request.endpoint not in (None, "static") and not request.path.startswith(("/photo", "/static")):
        try: maybe_refresh_stock()
        except Exception as e: app.logger.warning("stock refresh: %s", e)

@app.context_processor
def _stock_status():
    m = _read_marker()
    if not m: return {"stock_status": None}
    if m.get("finished"): return {"stock_status": f'наличности в магазините: обновени {m["date"][8:]}.{m["date"][5:7]} в {m["finished"]}'}
    return {"stock_status": "↻ обновяват се наличностите в магазините…"}
def agg_avail(rows, f="availability"):
    """налично, ако поне един е наличен; иначе „за поръчка“, ако поне един е такъв; иначе неналично (неизвестните се пропускат)"""
    s = {(r[f] if isinstance(r, dict) else r) for r in rows if (r[f] if isinstance(r, dict) else r)}
    return "in" if "in" in s else "order" if "order" in s else "out" if "out" in s else None

def steel_key(r):
    """ключ на бройките за цял стоманен продукт (вид · цвят · форма, без размер)"""
    return f'steel|{r["kind"] or ""}|{r["color"] or ""}|{r["shape"] or ""}'

def skey(r):
    """ключ на физическата наличност: за мъниста бранд|код|размер, за останалото вид|цвят|форма|размер"""
    if r["category"] == "seed bead": return f'{r["brand"]}|{r["code"]}|{r["size"] or ""}'
    return f'{r["category"]}|{r["kind"] or ""}|{r["color"] or ""}|{r["shape"] or ""}|{r["size"] or ""}'

def natkey(s):
    m = re.match(r"\s*(\d+(?:[.,]\d+)?)", s)
    return (0, float(m.group(1).replace(",", ".")), s) if m else (1, 0, s)

TABS = [("seed bead", "Мъниста"), ("stone", "Камъни"), ("pearl", "Перли"), ("steel", "Стоманени елементи"), ("wire", "Тел")]
COLS = {
    "seed bead": [("Бранд", "brand"), ("Код", "code"), ("Цвят", "color"), ("Размер / тип", "size")],
    "stone": [("Камък", "kind"), ("Цвят", "color"), ("Форма", "shape"), ("Размер (мм)", "size"), ("Произход", "origin")],
    "pearl": [("Тип", "kind"), ("Цвят", "color"), ("Размер (мм)", "size"), ("Материал", "origin")],
    "steel": [("Тип", "kind"), ("Цвят / метал", "color"), ("Размер (мм)", "size"), ("Материал", "origin")],
    "wire": [("Тип", "kind"), ("Цвят / метал", "color"), ("Дебелина (мм)", "size"), ("Материал", "origin")]}
MAT_FIELDS = ["category", "kind", "brand", "code", "color", "shape", "size", "shop_id",
              "pack_price", "pack_qty", "link", "origin", "checked_on", "notes", "color_id"]

def make_resolver(rows, want="hex"):
    """Цветът на материала се съпоставя с таблицата с цветове: име, основа на името (жълто -> жълт) и псевдоними.
    Печели най-дългото съвпадение."""
    pats = []
    for name, hx, aliases in rows:
        val = hx if want == "hex" else name
        for n in [name] + [x for x in (aliases or "").split(",")]:
            n = n.strip().lower()
            if not n: continue
            pats.append((n, val))
            if len(n) > 3 and n[-1] in "аоеиюя": pats.append((n[:-1], val))
    pats.sort(key=lambda p: -len(p[0]))
    def resolve(color):
        c = (color or "").lower()
        for p, h in pats:
            if p in c: return h
        return None
    return resolve

DEFAULT_COLORS = [("червено","#d0202a","червен"),("оранжево","#f28c28","оранжев"),("жълто","#f5d63d","жълт"),("зелено","#2e9e4f","зелен"),
 ("синьо","#2563c9","син"),("светлосиньо","#8ec5f0","светлосин,небесно"),("тъмносиньо","#14285a","тъмносин,нейви"),("лилаво","#7b3fb0","лилав,виолет"),
 ("розово","#f08cb4","розов,пудра"),("бяло","#fafafa","бял"),("черно","#161616","черен"),("сиво","#8a8a8a","сив,графит"),("кафяво","#7a4a26","кафяв,шоколад"),
 ("бежово","#d9c3a0","бежов,екрю"),("кремаво","#f3ead0","кремав"),("златно","#d4a82a","златист,злато,gold"),("сребърно","#c4c7cc","сребърен,сребро,silver"),
 ("бронзово","#a8743a","бронз"),("мед","#b4612f","медно"),("кристал","#eaf3f8","crystal"),("бордо","#6e1423",""),("тюркоаз","#2bb5b0","тюркоазен"),
 ("мента","#9be3c4","ментов"),("праскова","#f7b48a","прасковен,шампанско"),("мораво","#5d2b84","морав")]

def seed_colors(c):
    if c.execute("SELECT COUNT(*) FROM colors").fetchone()[0] == 0:
        c.executemany("INSERT INTO colors(name,hex,aliases) VALUES(?,?,?)", DEFAULT_COLORS)

def color_rows(conn):
    return conn.execute("SELECT id,name,CASE WHEN is_multi THEN 'multi' ELSE hex END,aliases FROM colors ORDER BY name").fetchall()

def db():
    if "db" not in g:
        g.db = sqlite3.connect(os.path.join(DATA, "stitchgrid.db"), timeout=30)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys=ON")
        rows = color_rows(g.db)
        res, byid = make_resolver([(r[1], r[2], r[3]) for r in rows]), {r[0]: r[2] for r in rows}
        namer, byname = make_resolver([(r[1], r[2], r[3]) for r in rows], "name"), {r[0]: r[1] for r in rows}
        g.db.create_function("color_name", 2, lambda cid, color: byname.get(cid) or namer(color))
        g.db.create_function("color_hex", 1, res)
        g.db.create_function("eff_hex", 3, lambda h, cid, color: h or byid.get(cid) or res(color))
    return g.db

@app.teardown_appcontext
def close(_):
    d = g.pop("db", None)
    if d: d.close()

with sqlite3.connect(os.path.join(DATA, "stitchgrid.db"), timeout=60) as c:
    c.execute("PRAGMA journal_mode=WAL")   # четене по време на запис (напр. при теглене на снимки)
    c.executescript(open(os.path.join(os.path.dirname(__file__), "schema.sql")).read())
    if "hex" not in [r[1] for r in c.execute("PRAGMA table_info(materials)")]:
        c.execute("ALTER TABLE materials ADD COLUMN hex TEXT")
    if "is_multi" not in [r[1] for r in c.execute("PRAGMA table_info(colors)")]:
        c.execute("ALTER TABLE colors ADD COLUMN is_multi INTEGER DEFAULT 0")
        c.execute("INSERT OR IGNORE INTO colors(name,hex,aliases,is_multi) VALUES('многоцветен','#cccccc','шарен,шарено,многоцветно,микс,mix,мултиколор,multicolor,multi',1)")
    for _col in ("availability", "avail_raw", "avail_at"):
        if _col not in [r[1] for r in c.execute("PRAGMA table_info(materials)")]:
            c.execute(f"ALTER TABLE materials ADD COLUMN {_col} TEXT")
    if "color_id" not in [r[1] for r in c.execute("PRAGMA table_info(materials)")]:
        c.execute("ALTER TABLE materials ADD COLUMN color_id INTEGER REFERENCES colors(id) ON DELETE SET NULL")
    for _col, _typ in (("num", "INTEGER"), ("video_url", "TEXT"), ("pin_url", "TEXT"), ("scheme_url", "TEXT"), ("mats", "TEXT"), ("size_colors", "TEXT"), ("extra", "TEXT"), ("status", "TEXT DEFAULT 'available'")):
        if _col not in [r[1] for r in c.execute("PRAGMA table_info(models)")]:
            c.execute(f"ALTER TABLE models ADD COLUMN {_col} {_typ}")
    c.execute("CREATE TABLE IF NOT EXISTS stock_qty(key TEXT PRIMARY KEY, qty INTEGER NOT NULL DEFAULT 0)")
    if "buy" not in [r[1] for r in c.execute("PRAGMA table_info(stock_qty)")]:
        c.execute("ALTER TABLE stock_qty ADD COLUMN buy INTEGER NOT NULL DEFAULT 0")
    if "clasp_id" not in [r[1] for r in c.execute("PRAGMA table_info(model_variants)")]:
        c.execute("ALTER TABLE model_variants ADD COLUMN clasp_id INTEGER REFERENCES materials(id) ON DELETE SET NULL")
    if "status" not in [r[1] for r in c.execute("PRAGMA table_info(model_variants)")]:
        c.execute("ALTER TABLE model_variants ADD COLUMN status TEXT DEFAULT 'available'")
    seed_colors(c)

def embed_src(url):
    """Линк към видео/пин -> адрес за вграждане в iframe (или None)."""
    if not url: return None
    u = urlparse(url if "//" in url else "https://" + url); h = (u.hostname or "").lower().removeprefix("www.")
    if h == "youtu.be" and u.path.strip("/"): return "https://www.youtube-nocookie.com/embed/" + u.path.strip("/")
    if h.endswith("youtube.com"):
        v = parse_qs(u.query).get("v")
        if v: return "https://www.youtube-nocookie.com/embed/" + v[0]
    if h.endswith("facebook.com"): return "https://www.facebook.com/plugins/video.php?show_text=false&href=" + quote(url, safe="")
    if h.endswith("pinterest.com"):
        m = re.search(r"/pin/(\d+)", u.path)
        if m: return "https://assets.pinterest.com/ext/embed.html?id=" + m.group(1)
    return None

def material_choices():
    return db().execute("""SELECT m.id, m.hex, COALESCE(m.kind,m.brand,m.category)||' · '||COALESCE(m.color,'')||' · '||COALESCE(m.size,'')
        ||' · '||COALESCE(s.name,'') AS label FROM materials m LEFT JOIN shops s ON s.id=m.shop_id ORDER BY label LIMIT 3000""").fetchall()

def num(x):
    try: return float(x)
    except (TypeError, ValueError): return None

def form_material():
    f = request.form
    v = {k: (f.get(k) or None) for k in MAT_FIELDS}
    v["shop_id"] = int(v["shop_id"]) if v["shop_id"] else None
    v["color_id"] = int(v["color_id"]) if v["color_id"] else None
    if v["color_id"] and not v.get("color"):
        r = db().execute("SELECT name FROM colors WHERE id=?", (v["color_id"],)).fetchone()
        v["color"] = r[0] if r else None
    v["pack_price"], v["pack_qty"] = num(v["pack_price"]), num(v["pack_qty"])
    return v

def save_photo(file, caption, model_id=None, material_id=None):
    if not file or not file.filename: return
    ext = os.path.splitext(file.filename)[1].lower() or ".jpg"
    if ext not in (".jpg", ".jpeg", ".png", ".webp", ".gif", ".heic"): return
    name = uuid.uuid4().hex + ext
    file.save(os.path.join(PHOTOS, name))
    db().execute("INSERT INTO photos(filename,caption,model_id,material_id) VALUES(?,?,?,?)",
                 (name, caption or None, model_id, material_id))

@app.route("/")
def index(): return redirect(url_for("materials"))

@app.route("/photo/<name>")
def photo(name): return send_from_directory(PHOTOS, name)

# ---------- materials ----------
BRAND_PRIORITY = ["Preciosa Ornela", "Miyuki", "Toho", "Miyuki Delica"]   # кодът на първия налично бранд е основен
brand_rank = lambda b: BRAND_PRIORITY.index(b) if b in BRAND_PRIORITY else len(BRAND_PRIORITY)
PRODUCT_KEYS = {"seed bead": ("color",), "stone": ("kind", "color", "shape"), "pearl": ("kind", "color"), "steel": ("kind", "color", "shape"), "wire": ("kind", "color")}

RING_COLOR = {"—": "Сребристо", "Сребристо": "Сребристо", "Платина": "Сребристо", "Златисто": "Златисто", "Розово": "Розово", "Черно": "Черно"}
def attach_rings(d, products):
    """Към карабинките добавя подходящи халки по размер на закопчалката: същия цвят и външен диаметър ~0,4–0,55 от дължината ѝ."""
    rings = [dict(r) for r in d.execute("""SELECT m.*, s.name AS shop FROM materials m LEFT JOIN shops s ON s.id=m.shop_id
                                           WHERE m.category='steel' AND m.kind='Халка'""")]
    for p in products:
        p["rings"], p["ring_note"], p["ring_sizes"] = [], None, []
        if p["title"] != "Карабинка с халкичка": continue
        col = RING_COLOR.get(p["color"] or "—")
        if any("включени свързващи халки" in (o["notes"] or "") for o in p["offers"]): p["ring_note"] = "Комплектът е с включени халки."
        if not col:
            p["ring_note"] = p["ring_note"] or "Няма намерени отделни халки в този цвят."; continue
        for sz in sorted({float(x) for x in p["sizes"] if re.fullmatch(r"\d+(\.\d+)?", x)}):
            lo, hi = round(sz * 0.4), round(sz * 0.55)
            found = []
            for r in rings:
                try: rs = float(r["size"])
                except (TypeError, ValueError): continue
                if r["color"] == col and lo <= rs <= hi:
                    found.append({"size": r["size"], "shop": r["shop"], "link": r["link"], "price": r["pack_price"], "qty": r["pack_qty"], "notes": r["notes"]})
            found.sort(key=lambda x: (float(x["size"]), (x["price"] or 0) / (x["qty"] or 1)))
            p["ring_sizes"].append({"size": f"{sz:g}", "range": f"Ø{lo}–{hi} мм" if lo != hi else f"Ø{lo} мм", "rings": found})

@app.route("/materials")
def materials():
    cat = request.args.get("cat", "")
    if cat not in COLS: cat = TABS[0][0]
    d = db()
    all_rows = d.execute("""SELECT m.*, eff_hex(m.hex, m.color_id, m.color) AS eff_hex, color_name(m.color_id, m.color) AS color_name,
             s.name AS shop, s.website AS shop_url, CASE WHEN m.pack_qty>0 THEN m.pack_price/m.pack_qty END AS unit_price,
             (SELECT filename FROM photos p WHERE p.material_id=m.id LIMIT 1) AS thumb
             FROM materials m LEFT JOIN shops s ON s.id=m.shop_id WHERE m.category=?
             ORDER BY m.kind, m.brand, m.code, m.color, unit_price""", (cat,)).fetchall()
    all_rows = [dict(r) for r in all_rows]
    for r in all_rows: r["_pk"], r["via"] = tuple(r[f] or "" for f in PRODUCT_KEYS[cat]), False
    pkey = lambda r: r["_pk"]
    own_first, by_code, art = {}, {}, {}
    for r in all_rows:
        own_first.setdefault(r["_pk"], r); by_code.setdefault((r["brand"], r["code"]), []).append(r)
        if r["link"]: art.setdefault((r["brand"], r["code"]), r["link"])   # най-евтината оферта със линк (редовете са по цена)
    eqs = {}
    if cat == "seed bead":
        for e in d.execute("SELECT * FROM equivalents WHERE status!='rejected' ORDER BY status DESC, brand, code"):
            eqs.setdefault(e["color_key"], []).append(dict(e, url=art.get((e["brand"], e["code"]))))
            tkey, t = (e["color_key"],), own_first.get((e["color_key"],))
            if e["status"] != "confirmed" or not t: continue
            for r in by_code.get((e["brand"], e["code"]), []):    # приетият еквивалент се показва с офертите си в списъка на цвета
                if r["_pk"] != tkey:
                    all_rows.append(dict(r, _pk=tkey, via=True, color=t["color"], color_name=t["color_name"], eff_hex=t["eff_hex"]))
    facets_def = FACETS[cat]
    sel = {p: set(request.args.getlist(p)) for p, _ in facets_def}
    field = {"color": "color_name"}
    def val(r, p):
        v = r[field.get(p, p)]
        return str(v) if v not in (None, "") else NONE
    def ok(r, skip=None):
        return all(not sel[p] or val(r, p) in sel[p] for p, _ in facets_def if p != skip)
    hexes = {r[1]: r[2] for r in color_rows(d)}
    facets = []
    for p, label in facets_def:
        keys = {}   # стойност -> множество от продукти (броим продукти, не оферти)
        for r in all_rows:
            if ok(r, skip=p): keys.setdefault(val(r, p), set()).add(pkey(r))
        counts = {v: len(s) for v, s in keys.items()}
        for v in sel[p]: counts.setdefault(v, 0)
        if len(counts) < 2 and not sel[p]: continue
        vals = sorted(counts, key=natkey if p == "size" else (lambda s: (s == NONE, s.lower())))
        opts = [{"value": v, "label": ("(не е зададено)" if v == NONE and p != "color" else "(без цвят)" if v == NONE else v),
                 "count": counts[v], "checked": v in sel[p], "hex": hexes.get(v) if p == "color" else None} for v in vals]
        facets.append({"param": p, "label": label, "options": opts, "active": bool(sel[p]), "chips": p in CHIP_PARAMS, "pinned": p == facets_def[0][0]})
    # групиране на съвпадащите оферти в продукти
    groups = {}
    for r in all_rows:
        if ok(r): groups.setdefault(pkey(r), []).append(r)
    full = {}
    for r in all_rows: full.setdefault(pkey(r), []).append(r)
    stock = dict(d.execute("SELECT key, status FROM stock").fetchall())
    qtys = {k: (q, b) for k, q, b in d.execute("SELECT key, qty, buy FROM stock_qty")}
    products = []
    for key, offers in groups.items():
        for r in offers: r["_key"] = skey(r); r["_mine"] = stock.get(r["_key"], "out"); r["_qty"], r["_buy"] = qtys.get(r["_key"], (0, 0))
        sk = (lambda r: (brand_rank(r["brand"]), r["brand"] or "", r["code"] or "", natkey(str(r["size"] or "")), r["unit_price"] if r["unit_price"] is not None else 1e9)) \
             if cat == "seed bead" else (lambda r: (natkey(str(r["size"] or "")), r["unit_price"] if r["unit_price"] is not None else 1e9))
        for r in offers: r["_form"] = r["shape"] or ("Кръгли" if cat == "seed bead" else "")
        if cat == "seed bead":   # групи: размер (кръгли първи), после бранд и код
            offers = sorted(offers, key=lambda r: (r["_form"] != "Кръгли", r["_form"], natkey(str(r["size"] or "")), brand_rank(r["brand"]), r["brand"] or "", r["code"] or "", r["unit_price"] if r["unit_price"] is not None else 1e9))
        else:
            offers = sorted(offers, key=lambda r: (r["_form"] != "Кръгли", r["_form"] or "~", sk(r)))
        f, alts = offers[0], []
        if cat == "seed bead":   # основен е кодът на Preciosa Ornela (където го има), останалите са еквиваленти; не зависи от филтрите
            codes = sorted({(r["brand"], r["code"]) for r in full[key]}, key=lambda bc: (brand_rank(bc[0]), bc[0] or "", bc[1] or ""))
            main = codes[0]; title = f"{main[0]} {main[1]}"
            alts = [f"{b} {c}" for b, c in codes[1:]]
        else:
            title = f["kind"] or ""
        prices = [r["unit_price"] for r in offers if r["unit_price"] is not None]
        tree = []
        if cat == "seed bead":   # размер (11/0) -> бранд -> оферти; при няколко кода на бранда - отделна група за всеки код
            def szl(r):
                m = re.match(r"\d+/0", r["size"] or ""); return m.group(0) if m else (r["size"] or "—")
            for r in offers:
                sz = szl(r)
                if not tree or tree[-1]["name"] != sz: tree.append({"name": sz, "brands": []})
                multi = len({(x["code"] or "").lstrip("0") for x in offers if x["brand"] == r["brand"]}) > 1   # 01710 и 1710 са един и същ код
                name = f'{r["brand"]} {r["code"]}' if multi else r["brand"]
                if not tree[-1]["brands"] or tree[-1]["brands"][-1]["name"] != name: tree[-1]["brands"].append({"name": name, "code": None if multi else r["code"], "via": r["via"], "rows": []})
                tree[-1]["brands"][-1]["rows"].append(r)
            for s in tree:
                for b in s["brands"]:
                    b["avail"] = agg_avail(b["rows"]); b["key"] = skey(b["rows"][0]); b["mine"] = stock.get(b["key"], "out")
                _pr = [r["unit_price"] for b in s["brands"] for r in b["rows"] if r["unit_price"] is not None]; s["min_price"] = min(_pr) if _pr else None
                s["avail"] = agg_avail([r for b in s["brands"] for r in b["rows"]]); s["mine"] = agg_avail([{"m": b["mine"]} for b in s["brands"]], "m")
        products.append({"title": title or (f["color"] or "—"), "color": f["color"], "eff_hex": f["eff_hex"], "shape": f["shape"],
                         "thumb": next((r["thumb"] for r in offers if r["thumb"] and not r["via"]), None) or next((r["thumb"] for r in offers if r["thumb"]), None),
                         "anchor": hashlib.md5("|".join(key).encode()).hexdigest()[:10], "offers": offers, "tree": tree, "avail": agg_avail(offers), "mine": agg_avail([{"m": stock.get(skey(r), "out")} for r in offers], "m"), "id": f["id"], "alts": alts, "show_brand": cat == "seed bead", "equivs": eqs.get(f["color"], []), "color_key": f["color"],
                         "sizes": sorted({str(r["size"]) for r in offers if r["size"]}, key=natkey),
                         "n_shops": len({r["shop"] for r in offers if r["shop"]}), "min_price": min(prices) if prices else None})
    favs = fav_set("material")
    qrows = {k: (q, b) for k, q, b in d.execute("SELECT key, qty, buy FROM stock_qty")} if cat == "steel" else {}
    for p in products:
        if cat == "steel":
            p["qty_key"] = steel_key(p["offers"][0]); p["qty"], p["buy"] = qrows.get(p["qty_key"], (0, 0))
        pk = "|".join((cat,) + p["offers"][0]["_pk"])
        p["fav_key"], p["fav"] = pk, pk in favs
    if cat == "steel": attach_rings(d, products)
    q = request.args.get("q", "").strip()
    if q:   # търсене по номер/код (без значение водещите нули), бранд, цвят; включва и еквивалентните кодове
        def hay(p):
            parts = [p["title"], p["color"] or "", p["color_key"] or ""] + [f'{r["brand"] or ""} {r["code"] or ""} {(r["code"] or "").lstrip("0")} {r["kind"] or ""}' for r in p["offers"]] \
                    + [f'{e["brand"]} {e["code"]} {e["code"].lstrip("0")}' for e in p["equivs"]] + p["alts"]
            return " ".join(parts).lower()
        toks = [t.lstrip("0") or t for t in q.lower().split()]
        products = [p for p in products if all(t in hay(p) for t in toks)]
    only_fav = bool(request.args.get("fav"))
    if only_fav: products = [p for p in products if p["fav"]]
    view = "list" if request.args.get("view") == "list" else "cards"
    keep = [(k, v) for k in request.args.keys() if k != "view" for v in request.args.getlist(k)]
    view_urls = {"list": "/materials?" + urlencode(keep + [("view", "list")]), "cards": "/materials?" + urlencode(keep)}
    counts_cat = dict(d.execute("""SELECT category, COUNT(*) FROM (SELECT DISTINCT category, kind, color, shape FROM materials WHERE category!='seed bead')
                                   GROUP BY category""").fetchall())
    counts_cat["seed bead"] = d.execute("SELECT COUNT(DISTINCT color) FROM materials WHERE category='seed bead'").fetchone()[0]
    return render_template("materials.html", q=q, av_label=AV_LABEL, products=products, n_offers=sum(len(p["offers"]) for p in products), cat=cat, tabs=TABS,
                           counts=counts_cat, only_fav=only_fav, fav_url="/materials?" + urlencode([(k, v) for k in request.args.keys() if k != "fav" for v in request.args.getlist(k)] + ([] if only_fav else [("fav", "1")])), facets=facets, any_filter=any(sel.values()), total=len({pkey(r) for r in all_rows if not r["via"]}),
                           view=view, view_urls=view_urls, brands=[r[0] for r in d.execute("SELECT DISTINCT brand FROM materials WHERE brand IS NOT NULL ORDER BY brand")], active=active_filters(request.args, facets, "/materials"))

@app.route("/materials/new", methods=["GET", "POST"])
@app.route("/materials/<int:id>", methods=["GET", "POST"])
def material(id=None):
    d = db()
    if request.method == "POST":
        v = form_material()
        if id:
            d.execute("UPDATE materials SET " + ",".join(f"{k}=?" for k in MAT_FIELDS) + ",source='manual' WHERE id=?",
                      [v[k] for k in MAT_FIELDS] + [id])
        else:
            id = d.execute("INSERT INTO materials(" + ",".join(MAT_FIELDS) + ") VALUES(" + ",".join("?" * len(MAT_FIELDS)) + ")",
                           [v[k] for k in MAT_FIELDS]).lastrowid
        for f in request.files.getlist("photos"): save_photo(f, request.form.get("caption"), material_id=id)
        d.commit()
        flash("Материалът е запазен.")
        nxt = request.form.get("next", "")
        if "stay" in request.form or not (nxt.startswith("/") and not nxt.startswith("//")):
            return redirect(url_for("material", id=id))
        return redirect(nxt)
    m = d.execute("SELECT * FROM materials WHERE id=?", (id,)).fetchone() if id else {}
    ref = urlparse(request.referrer or "")
    nxt = (ref.path + ("?" + ref.query if ref.query else "")) if ref.netloc == request.host and not ref.path.startswith("/materials/") else ""
    if not nxt: nxt = "/materials"
    if id and not m: abort(404)
    shops = d.execute("SELECT id,name FROM shops ORDER BY name").fetchall()
    photos = d.execute("SELECT * FROM photos WHERE material_id=?", (id,)).fetchall() if id else []
    used = d.execute("SELECT md.id,md.name FROM model_materials mm JOIN models md ON md.id=mm.model_id WHERE mm.material_id=?", (id,)).fetchall() if id else []
    resolver = make_resolver([(r[1], r[2], r[3]) for r in color_rows(d)])
    auto_hex = resolver(m["color"]) if m else None
    return render_template("material.html", m=m, shops=shops, cats=CATS, photos=photos, used=used, nxt=nxt, auto_hex=auto_hex,
                           colors=color_rows(d), default_cat=request.args.get("cat", ""))

@app.post("/materials/<int:id>/delete")
def material_delete(id):
    db().execute("DELETE FROM materials WHERE id=?", (id,)); db().commit()
    return redirect(url_for("materials"))

# ---------- любими и цветови вариации ----------
def fav_set(kind): return {r[0] for r in db().execute("SELECT key FROM favorites WHERE kind=?", (kind,))}

@app.post("/fav")
def fav_toggle():
    kind, key = request.form.get("kind"), request.form.get("key", "")
    if kind not in ("model", "material") or not key: abort(400)
    d = db()
    if d.execute("DELETE FROM favorites WHERE kind=? AND key=?", (kind, key)).rowcount: on = False
    else: d.execute("INSERT INTO favorites(kind,key) VALUES(?,?)", (kind, key)); on = True
    d.commit()
    return {"fav": on}

def mat_label(r):
    main = f'{r["brand"]} {r["code"]}'.strip() if r["code"] else (r["kind"] or r["brand"] or r["category"])
    return " · ".join(x for x in (main, r["color"] or r["cname"], r["size"]) if x)   # пълното име на цвета от магазина

CLASP_KINDS = ("Карабинка с халкичка", "Карабинка с удължител", "Магнитна", "Други")
def clasp_options():
    """закопчалките (стоманени елементи) за избор към цветова вариация"""
    out = []
    for r in db().execute("""SELECT m.id, m.kind, m.color, m.shape, m.size, s.name AS shop FROM materials m LEFT JOIN shops s ON s.id=m.shop_id
                             WHERE m.category='steel' AND m.kind IN (%s) ORDER BY m.kind, m.color, CAST(m.size AS REAL)""" % ",".join("?" * len(CLASP_KINDS)), CLASP_KINDS):
        out.append({"id": r["id"], "kind": r["kind"], "label": " · ".join(x for x in (r["color"], r["shape"], (r["size"] + " мм") if r["size"] else None, r["shop"]) if x and x != "—")})
    return out

def variants_of(model_ids=None):
    """-> {model_id: [{id,name,note,mats:[{mid,label,hex,qty,note}]}]}"""
    q = """SELECT v.id AS vid, v.model_id, v.name AS vname, v.note AS vnote, v.status AS vstatus, v.clasp_id AS clasp_id, vm.qty, vm.note AS mnote, m.id AS mid, m.category, m.kind, m.brand, m.code, m.size, m.shape, m.color,
           color_name(m.color_id, m.color) AS cname, eff_hex(m.hex, m.color_id, m.color) AS hex
           FROM model_variants v LEFT JOIN variant_materials vm ON vm.variant_id=v.id LEFT JOIN materials m ON m.id=vm.material_id"""
    args = ()
    if model_ids is not None: q += " WHERE v.model_id IN (%s)" % ",".join("?" * len(model_ids)); args = tuple(model_ids)
    out, by_id = {}, {}
    stock = dict(db().execute("SELECT key, status FROM stock").fetchall())
    qtys = {k: (q, b) for k, q, b in db().execute("SELECT key, qty, buy FROM stock_qty")}
    clasps = {r["id"]: dict(r) for r in db().execute("""SELECT m.id, m.kind, m.color, m.size, m.link, s.name AS shop FROM materials m LEFT JOIN shops s ON s.id=m.shop_id WHERE m.category='steel'""")}
    for r in db().execute(q + " ORDER BY v.position, v.id, m.brand, m.color", args):
        v = by_id.get(r["vid"])
        if not v:
            v = by_id[r["vid"]] = {"id": r["vid"], "name": r["vname"], "note": r["vnote"], "status": r["vstatus"] or "available", "mats": [], "clasp_id": r["clasp_id"], "clasp": clasps.get(r["clasp_id"])}
            out.setdefault(r["model_id"], []).append(v)
        if r["mid"]: key = skey(r); v["mats"].append({"mid": r["mid"], "label": mat_label(r), "hex": r["hex"], "qty": r["qty"], "note": r["mnote"], "key": (steel_key(r) if r["category"] == "steel" else key), "mine": stock.get(key, "out"), "steel": r["category"] == "steel", "stock_qty": qtys.get(steel_key(r), (0, 0))[0], "stock_buy": qtys.get(steel_key(r), (0, 0))[1]})
    return out

def _num_re(n):
    return re.compile(r"(?<![\d.x])" + re.escape(n).replace(r"\.", "[.,]") + r"\s*(mm|мм)\b", re.I)

def tag_matcher(tag):
    """Таг от модела (11/0, 6mm, туин…) -> функция r -> bool върху ред от каталога; None ако няма съответствие."""
    t = tag.strip().lower()
    m = re.match(r"^(\d+)/0$", t)
    if m:
        n = m.group(1)
        return lambda r: r["category"] == "seed bead" and bool(re.match(rf"(delica\s+)?{n}/0", (r["size"] or "").lower()))
    m = re.match(r"^(\d+(?:[.,]\d+)?)\s*(?:mm|мм)\s*(.*)$", t)
    if m:
        n, mod = m.group(1).replace(",", "."), m.group(2).strip()
        rx = _num_re(n)
        def base(r):
            sz = (r["size"] or "").replace(",", ".")
            if r["category"] == "seed bead": return bool(rx.search(sz))
            return sz in (n, n + ".0")
        if not mod: return base
        txt = lambda r: " ".join(str(r[k] or "") for k in ("kind", "shape", "size", "brand")).lower()
        return lambda r: base(r) and mod in txt(r)
    for key, words in (("туин", ("туин",)), ("тръбичк", ("тръбичка", "bugle")), ("капк", ("капка", "drop"))):
        if t.startswith(key): return lambda r, w=words: any(x in (r["size"] or "").lower() or x in (r["kind"] or "").lower() for x in w)
    return None

def model_tags(mats, rows):
    """-> [{tag, ids, count, url}]: таговете на модела и съответните им материали от каталога."""
    out = []
    for tag in [x.strip() for x in (mats or "").split(",") if x.strip()]:
        f, ids, url = tag_matcher(tag), [], None
        if f:
            hit = [r for r in rows if f(r)]
            if not hit and re.search(r"\d\s*(mm|мм)\s+\S", tag.lower()):   # няма „ромб“ и т.н. в каталога -> само размерът
                f = tag_matcher(re.match(r"^\s*[\d.,]+\s*(?:mm|мм)", tag.lower()).group(0)); hit = [r for r in rows if f(r)]
            ids = [r["id"] for r in hit]
            if hit:   # линк към каталога: категорията с най-много съвпадения и нейните размери
                cat = max({r["category"] for r in hit}, key=lambda c: sum(r["category"] == c for r in hit))
                sizes = sorted({r["size"] for r in hit if r["size"] and r["category"] == cat})
                if sizes: url = "/materials?" + urlencode([("cat", cat)] + [("size", z) for z in sizes])
        out.append({"tag": tag, "ids": ids, "count": len(ids), "url": url})
    return out

@app.post("/models/<int:id>/variants")
def variant_add(id):
    name = request.form.get("name", "").strip() or "Вариация"
    d = db()
    pos = d.execute("SELECT COALESCE(MAX(position),0)+1 FROM model_variants WHERE model_id=?", (id,)).fetchone()[0]
    vid = d.execute("INSERT INTO model_variants(model_id,name,note,position) VALUES(?,?,?,?)", (id, name, request.form.get("note") or None, pos)).lastrowid
    d.commit()
    return redirect(url_for("model", id=id) + f"#v{vid}")

@app.post("/variants/<int:vid>")
def variant_edit(vid):
    d = db(); mid = d.execute("SELECT model_id FROM model_variants WHERE id=?", (vid,)).fetchone() or abort(404)
    d.execute("UPDATE model_variants SET name=?, note=? WHERE id=?", (request.form.get("name", "").strip() or "Вариация", request.form.get("note") or None, vid))
    if request.form.get("status") in STATUSES: d.execute("UPDATE model_variants SET status=? WHERE id=?", (request.form["status"], vid))
    if "clasp_id" in request.form:
        cid = request.form["clasp_id"]
        d.execute("UPDATE model_variants SET clasp_id=? WHERE id=?", (int(cid) if cid.isdigit() and d.execute("SELECT 1 FROM materials WHERE id=? AND category='steel'", (int(cid),)).fetchone() else None, vid))
    d.commit()
    return redirect(url_for("model", id=mid[0]) + f"#v{vid}")

@app.post("/stockqty")
def stock_qty_set():
    k, field = request.form["key"], request.form.get("field", "qty")
    if field not in ("qty", "buy"): abort(400)
    try: q = max(0, min(100000, int(float(request.form.get("qty", "0") or 0))))
    except ValueError: abort(400)
    d = db(); d.execute(f"INSERT INTO stock_qty(key,{field}) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET {field}=excluded.{field}", (k, q)); d.commit()
    return {"qty": q, "field": field}

@app.post("/stock/json")
def stock_json():
    k, st = request.form["key"], request.form["status"]
    if st not in AV_LABEL: abort(400)
    d = db()
    if st == "out": d.execute("DELETE FROM stock WHERE key=?", (k,))
    else: d.execute("INSERT INTO stock(key,status) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET status=excluded.status", (k, st))
    d.commit()
    return {"status": st}

@app.post("/variants/<int:vid>/status")
def variant_status(vid):
    st = request.form.get("status")
    if st not in STATUSES: abort(400)
    d = db()
    if not d.execute("UPDATE model_variants SET status=? WHERE id=?", (st, vid)).rowcount: abort(404)
    d.commit()
    return {"status": st}

@app.post("/variants/<int:vid>/delete")
def variant_delete(vid):
    d = db(); mid = d.execute("SELECT model_id FROM model_variants WHERE id=?", (vid,)).fetchone() or abort(404)
    d.execute("DELETE FROM model_variants WHERE id=?", (vid,)); d.commit()
    return redirect(url_for("model", id=mid[0]) + "#variants")

@app.post("/variants/<int:vid>/materials")
def variant_add_material(vid):
    d = db(); mid = d.execute("SELECT model_id FROM model_variants WHERE id=?", (vid,)).fetchone() or abort(404)
    d.execute("INSERT OR REPLACE INTO variant_materials(variant_id,material_id,qty,note) VALUES(?,?,?,?)",
              (vid, request.form["material_id"], num(request.form.get("qty")), request.form.get("note") or None)); d.commit()
    return redirect(url_for("model", id=mid[0]) + f"#v{vid}")

@app.post("/variants/<int:vid>/materials/<int:mid>/delete")
def variant_del_material(vid, mid):
    d = db(); m = d.execute("SELECT model_id FROM model_variants WHERE id=?", (vid,)).fetchone() or abort(404)
    d.execute("DELETE FROM variant_materials WHERE variant_id=? AND material_id=?", (vid, mid)); d.commit()
    return redirect(url_for("model", id=m[0]) + f"#v{vid}")

# ---------- models ----------
@app.route("/models")
def models():
    rows = db().execute("""SELECT md.*, (SELECT filename FROM photos p WHERE p.model_id=md.id LIMIT 1) AS thumb,
        (SELECT COUNT(*) FROM model_materials mm WHERE mm.model_id=md.id) AS n_mat FROM models md ORDER BY md.num IS NULL, md.num, md.created DESC""").fetchall()
    favs, only_fav = fav_set("model"), bool(request.args.get("fav"))
    st = request.args.get("status") if request.args.get("status") in STATUSES else ""
    vmap = variants_of()
    tiles = []
    for r in rows:
        if only_fav and str(r["id"]) not in favs: continue
        if st and (r["status"] or "available") != st: continue
        t = dict(r); t["fav"] = str(r["id"]) in favs; t["status"] = r["status"] or "available"; t["variants"] = vmap.get(r["id"], [])
        t["mat_list"] = [x.strip() for x in (r["mats"] or "").split(",") if x.strip()]
        t["title"] = re.sub(r"^\d+\s*", "", r["name"]).strip(" +") if r["num"] else r["name"]
        t["video"], t["scheme"] = embed_src(r["video_url"]), embed_src(r["scheme_url"])
        t["extras"] = json.loads(r["extra"]) if r["extra"] else {}
        tiles.append(t)
    return render_template("models.html", rows=tiles, only_fav=only_fav, n_fav=len(favs), st=st, statuses=STATUSES)

def norm_url(u):
    """Празно -> None; без схема -> https://; pin.it -> пълен адрес на пина."""
    u = (u or "").strip()
    if not u: return None
    if not u.startswith("http"): u = "https://" + u
    if "pin.it/" in u:
        try:
            import urllib.request   # само адресът след пренасочване; тялото не се чете
            req = urllib.request.Request(u, headers={"User-Agent": pinterest.UA})
            m = re.search(r"/pin/(\d+)", urllib.request.urlopen(req, timeout=15).geturl())
            if m: return f"https://www.pinterest.com/pin/{m.group(1)}/"
        except Exception: pass
    return u

def norm_tags(v):
    seen, out = set(), []
    for x in (v or "").split(","):
        x = x.strip()
        if x and x.lower() not in seen: seen.add(x.lower()); out.append(x)
    return ", ".join(out) or None

STATUSES = {"available": "Налично", "sold": "Продадено", "pending": "В изчакване"}

@app.post("/models/<int:id>/status")
def model_status(id):
    d = db()
    cur = d.execute("SELECT status FROM models WHERE id=?", (id,)).fetchone() or abort(404)
    new = request.form.get("status")
    if new not in STATUSES: abort(400)
    d.execute("UPDATE models SET status=? WHERE id=?", (new, id)); d.commit()
    return {"status": new}

@app.post("/models/new")
def model_new():
    f = request.form
    video, pin = norm_url(f.get("video_url")), norm_url(f.get("pin_url"))
    if video and "pinterest." in video: pin, video = pin or video, None   # Pinterest линкът не е видео
    num = f.get("num", "").strip()
    name = f["name"].strip()
    if num.isdigit(): name = f"{int(num)} {name}".strip()
    if not name:
        flash("Въведи номер или име на модела."); return redirect(url_for("models"))
    id = db().execute("INSERT INTO models(name,description,num,video_url,pin_url,scheme_url,mats) VALUES(?,?,?,?,?,?,?)",
                      (name, f.get("description") or None, int(num) if num.isdigit() else None, video, pin,
                       norm_url(f.get("scheme_url")), norm_tags(f.get("mats")))).lastrowid
    for fl in request.files.getlist("photos"): save_photo(fl, None, model_id=id)
    db().commit()
    return redirect(url_for("models") + f"#m{id}")

@app.route("/models/<int:id>", methods=["GET", "POST"])
def model(id):
    d = db()
    if request.method == "POST":
        f = request.form
        d.execute("UPDATE models SET name=?, description=?, video_url=?, pin_url=?, scheme_url=?, mats=? WHERE id=?",
                  (f["name"], f.get("description"), norm_url(f.get("video_url")), norm_url(f.get("pin_url")),
                   norm_url(f.get("scheme_url")), norm_tags(f.get("mats")), id))
        if f.get("status") in STATUSES: d.execute("UPDATE models SET status=? WHERE id=?", (f["status"], id))
        cur = {t.strip().lower() for t in (norm_tags(f.get("mats")) or "").split(",") if t.strip()}
        sc = {t: int(n) for t, n in zip(f.getlist("sc_tag"), f.getlist("sc_n")) if n.strip().isdigit() and int(n) > 0 and t.strip().lower() in cur}
        d.execute("UPDATE models SET size_colors=? WHERE id=?", (json.dumps(sc, ensure_ascii=False) if sc else None, id))
        for f in request.files.getlist("photos"): save_photo(f, request.form.get("caption"), model_id=id)
        d.commit()
        return redirect(url_for("model", id=id))
    m = d.execute("SELECT * FROM models WHERE id=?", (id,)).fetchone() or abort(404)
    photos = d.execute("SELECT * FROM photos WHERE model_id=?", (id,)).fetchall()
    used = d.execute("""SELECT mm.*, m.category, m.kind, m.brand, m.color, m.size, s.name AS shop,
        CASE WHEN m.pack_qty>0 THEN m.pack_price/m.pack_qty END AS unit_price
        FROM model_materials mm JOIN materials m ON m.id=mm.material_id LEFT JOIN shops s ON s.id=m.shop_id
        WHERE mm.model_id=?""", (id,)).fetchall()
    total = sum((u["qty"] or 0) * u["unit_price"] for u in used if u["unit_price"])
    choices = d.execute("""SELECT m.id, m.category||' · '||COALESCE(m.kind,m.brand,'')||' · '||COALESCE(m.color,'')||' · '||COALESCE(m.size,'')
        ||' · '||COALESCE(s.name,'') AS label FROM materials m LEFT JOIN shops s ON s.id=m.shop_id
        ORDER BY label LIMIT 2000""").fetchall()
    crows = [dict(r) for r in d.execute("""SELECT m.id, m.category, m.kind, m.brand, m.code, m.size, m.shape, m.color, color_name(m.color_id, m.color) AS cname
        FROM materials m ORDER BY m.category, m.brand, m.code, m.color""")]
    for r in crows: r["label"] = mat_label(r)
    tags = model_tags(m["mats"], crows)
    stock = dict(d.execute("SELECT key, status FROM stock").fetchall())
    info = {}
    for r in crows:
        k = skey(r); info[r["id"]] = [r["id"], r["label"], stock.get(k, "out"), k]
    def opts(ids):
        seen, out = set(), []
        for i in ids:
            if info[i][3] not in seen: seen.add(info[i][3]); out.append(info[i][:3])
        return out
    try: scount = json.loads(m["size_colors"] or "{}")
    except ValueError: scount = {}
    for t in tags: t["n"] = scount.get(t["tag"], 0)
    byid, variants = {r["id"]: r for r in crows}, variants_of([id]).get(id, [])
    for v in variants:   # предварително заредени размери: колко цвята от всеки размер са избрани и колко още липсват
        v["sizes"] = []
        for t in tags:
            if not t["n"]: continue
            fn = tag_matcher(t["tag"]); have = sum(1 for x in v["mats"] if fn and fn(byid[x["mid"]])) if fn else 0
            v["sizes"].append({"tag": t["tag"], "n": t["n"], "have": have, "missing": max(0, t["n"] - have)})
    tagopts = {t["tag"]: opts(t["ids"]) for t in tags if t["ids"]}
    tagopts["*"] = opts([r["id"] for r in crows])
    return render_template("model.html", m=m, photos=photos, used=used, total=total, choices=choices,
                           variants=variants, clasps=clasp_options(), tags=tags, tagopts=tagopts, statuses=STATUSES, is_fav=str(id) in fav_set("model"))

@app.post("/models/<int:id>/materials")
def model_add_material(id):
    db().execute("INSERT OR REPLACE INTO model_materials(model_id,material_id,qty,note) VALUES(?,?,?,?)",
                 (id, request.form["material_id"], num(request.form.get("qty")), request.form.get("note") or None))
    db().commit()
    return redirect(url_for("model", id=id))

@app.post("/models/<int:id>/materials/<int:mid>/delete")
def model_del_material(id, mid):
    db().execute("DELETE FROM model_materials WHERE model_id=? AND material_id=?", (id, mid)); db().commit()
    return redirect(url_for("model", id=id))

@app.post("/models/<int:id>/delete")
def model_delete(id):
    for p in db().execute("SELECT filename FROM photos WHERE model_id=?", (id,)):
        try: os.remove(os.path.join(PHOTOS, p[0]))
        except OSError: pass
    db().execute("DELETE FROM models WHERE id=?", (id,)); db().commit()
    return redirect(url_for("models"))

# ---------- photos ----------
@app.route("/photos")
def photos():
    rows = db().execute("""SELECT p.*, md.name AS model, m.color AS mcolor, m.kind AS mkind
        FROM photos p LEFT JOIN models md ON md.id=p.model_id LEFT JOIN materials m ON m.id=p.material_id
        ORDER BY p.created DESC""").fetchall()
    return render_template("photos.html", rows=rows)

@app.post("/photos/<int:id>/delete")
def photo_delete(id):
    r = db().execute("SELECT filename FROM photos WHERE id=?", (id,)).fetchone()
    if r:
        try: os.remove(os.path.join(PHOTOS, r[0]))
        except OSError: pass
        db().execute("DELETE FROM photos WHERE id=?", (id,)); db().commit()
    return redirect(request.referrer or url_for("photos"))

# ---------- shops ----------
@app.route("/shops", methods=["GET", "POST"])
def shops():
    if request.method == "POST":
        f = request.form
        db().execute("INSERT INTO shops(name,website,country,notes) VALUES(?,?,?,?)", (f["name"], f.get("website"), f.get("country"), f.get("notes")))
        db().commit()
    rows = db().execute("SELECT s.*, (SELECT COUNT(*) FROM materials m WHERE m.shop_id=s.id) AS n FROM shops s ORDER BY name").fetchall()
    per = {}
    for sid, cat, n in db().execute("SELECT shop_id, category, COUNT(*) FROM materials GROUP BY shop_id, category"):
        per.setdefault(sid, {})[cat] = n
    return render_template("shops.html", rows=rows, per=per, tabs=TABS)

# ---------- поръчка: всичко „за поръчка“ по магазини ----------
def order_items(d):
    """материали, отбелязани „за поръчка“: статус order в stock (мъниста/камъни/перли) + стоманени с бройки „за купуване“"""
    mats = [dict(r) for r in d.execute("""SELECT m.*, s.name AS shop, s.website AS shop_url, CASE WHEN m.pack_qty>0 THEN m.pack_price/m.pack_qty END AS unit_price
                                         FROM materials m LEFT JOIN shops s ON s.id=m.shop_id""")]
    by_key, by_steel = {}, {}
    for r in mats:
        by_key.setdefault(skey(r), []).append(r)
        if r["category"] == "steel": by_steel.setdefault(steel_key(r), []).append(r)
    items = []
    for k, st in d.execute("SELECT key, status FROM stock WHERE status='order' ORDER BY key"):
        offers = by_key.get(k, [])
        if offers: r = offers[0]; label = mat_label({**r, "cname": None})
        else:
            parts = k.split("|"); label = " · ".join(x for x in parts if x)
        items.append({"key": k, "label": label, "category": offers[0]["category"] if offers else k.split("|")[0], "need": None, "offers": offers})
    for k, buy in d.execute("SELECT key, buy FROM stock_qty WHERE buy>0 ORDER BY key"):
        offers = by_steel.get(k, [])
        label = " · ".join(x for x in k.split("|")[1:] if x and x != "—") or k
        items.append({"key": k, "label": label, "category": "steel", "need": buy, "offers": offers})
    return items

@app.route("/order")
def order_page():
    d = db(); items = order_items(d)
    shops, unavailable = {}, []
    for it in items:
        ok = [o for o in it["offers"] if o["availability"] in ("in", "order") or (o["availability"] is None and o["link"])]
        it["has_in"] = any(o["availability"] == "in" for o in it["offers"])
        if not it["has_in"] and not any(o["availability"] == "order" for o in it["offers"]): unavailable.append(it)
        for o in ok:
            sh = shops.setdefault(o["shop"] or "(без магазин)", {"name": o["shop"] or "(без магазин)", "url": o["shop_url"], "rows": []})
            sh["rows"].append({"item": it, "offer": o})
    for sh in shops.values():
        sh["rows"].sort(key=lambda x: (x["offer"]["availability"] != "in", x["item"]["label"], x["offer"]["unit_price"] or 1e9))
        sh["n_in"] = len({x["item"]["key"] for x in sh["rows"] if x["offer"]["availability"] == "in"})
        sh["n"] = len({x["item"]["key"] for x in sh["rows"]})
    for it in unavailable:
        it["reason"] = ("няма оферта в нито един магазин" if not it["offers"] else
                        "неналично във всички магазини" if all(o["availability"] == "out" for o in it["offers"]) else "няма данни за наличност")
    ordered = sorted(shops.values(), key=lambda s: (-s["n_in"], -s["n"], s["name"]))
    return render_template("order.html", shops=ordered, unavailable=unavailable, items=items, ts=max([o["avail_at"] or "" for it in items for o in it["offers"]] or [""]))

@app.post("/order/remove")
def order_remove():
    """маха материала от „за поръчка“ (за всички магазини): сваля статуса в stock или нулира „за купуване“ при стоманените"""
    k, d = request.form["key"], db()
    got = request.form.get("got")   # отметка: получено -> налично (стоманени: „за купуване“ се прибавя към наличните)
    if request.form.get("steel"): d.execute("UPDATE stock_qty SET qty=qty+CASE WHEN ? THEN buy ELSE 0 END, buy=0 WHERE key=?", (1 if got else 0, k))
    elif got: d.execute("INSERT INTO stock(key,status) VALUES(?,'in') ON CONFLICT(key) DO UPDATE SET status='in'", (k,))
    else: d.execute("DELETE FROM stock WHERE key=? AND status='order'", (k,))
    d.commit()
    return redirect(url_for("order_page"))

@app.post("/order/check")
def order_check():
    """проверява наличността в магазина за всички оферти на материалите „за поръчка“"""
    import fetch_stock
    from concurrent.futures import ThreadPoolExecutor
    d = db(); offers = [(o["id"], o["link"]) for it in order_items(d) for o in it["offers"] if (o["link"] or "").startswith("http")]
    def work(x):
        try: return (x[0],) + fetch_stock.check(x[1])
        except Exception: return None
    today, n = datetime.date.today().isoformat(), 0
    with ThreadPoolExecutor(4) as ex:
        for res in ex.map(work, offers):
            if not res: continue
            d.execute("UPDATE materials SET availability=?, avail_raw=?, avail_at=? WHERE id=?", (res[1], res[2], today, res[0])); n += 1
    d.commit(); flash(f"Проверени оферти: {n} от {len(offers)}")
    return redirect(url_for("order_page"))

# ---------- схеми за мъниста (редактор) ----------
def _pattern(id): return db().execute("SELECT * FROM patterns WHERE id=?", (id,)).fetchone() or abort(404)

@app.route("/patterns")
def patterns():
    rows = db().execute("SELECT id, title, pages, thumb, created, updated FROM patterns ORDER BY updated DESC, id DESC").fetchall()
    return render_template("patterns.html", rows=rows)

@app.post("/patterns/new")
def pattern_new():
    id = db().execute("INSERT INTO patterns(title) VALUES('Нова схема')").lastrowid; db().commit()
    return redirect(url_for("pattern", id=id))

@app.post("/patterns/upload")
def pattern_upload():
    f = request.files.get("file")
    try: d = json.loads(f.read().decode("utf-8")) if f else None
    except Exception: d = None
    if not isinstance(d, dict) or not (isinstance(d.get("pages"), list) or isinstance(d.get("cells"), list)):
        flash("Това не е валиден файл на StitchGrid (.json)."); return redirect(url_for("patterns"))
    title = (d.get("title") if isinstance(d.get("title"), str) else "") .strip()[:100] or os.path.splitext(f.filename or "")[0][:100] or "Схема"
    n = len(d["pages"]) if isinstance(d.get("pages"), list) else 1
    id = db().execute("INSERT INTO patterns(title,data,pages) VALUES(?,?,?)", (title, json.dumps(d, ensure_ascii=False), n)).lastrowid; db().commit()
    return redirect(url_for("pattern", id=id))

@app.route("/patterns/<int:id>")
def pattern(id):
    return render_template("pattern.html", p=_pattern(id))

@app.route("/patterns/<int:id>/editor")
def pattern_editor(id):
    p = _pattern(id)
    others = db().execute("SELECT id, title, pages FROM patterns WHERE id!=? ORDER BY updated DESC, id DESC", (id,)).fetchall()
    return render_template("pattern_editor.html", pid=id, title=p["title"], data=json.loads(p["data"]) if p["data"] else None, others=others)

@app.post("/api/patterns/<int:id>")
def pattern_save(id):
    _pattern(id)
    body = request.get_json(force=True, silent=True)
    d = body.get("data") if isinstance(body, dict) else None
    if not isinstance(d, dict) or not isinstance(d.get("pages"), list) or not (1 <= len(d["pages"]) <= 50): abort(400)
    title = (d.get("title") if isinstance(d.get("title"), str) else "").strip()[:100] or "Без име"
    thumb = body.get("thumb")
    if not (isinstance(thumb, str) and thumb.startswith("data:image/jpeg;base64,") and len(thumb) < 200_000): thumb = None
    db().execute("UPDATE patterns SET title=?, data=?, pages=?, thumb=COALESCE(?, thumb), updated=CURRENT_TIMESTAMP WHERE id=?",
                 (title, json.dumps(d, ensure_ascii=False), len(d["pages"]), thumb, id))
    db().commit()
    return {"ok": True}

@app.post("/patterns/<int:id>/delete")
def pattern_delete(id):
    db().execute("DELETE FROM patterns WHERE id=?", (id,)); db().commit()
    return redirect(url_for("patterns"))

# ---------- colours ----------
def clean_hex(h):
    h = (h or "").strip()
    if h and not h.startswith("#"): h = "#" + h
    return h.lower() if len(h) in (4, 7) and all(ch in "#0123456789abcdefABCDEF" for ch in h) else None

@app.route("/colors", methods=["GET", "POST"])
def colors():
    d = db()
    if request.method == "POST":
        act = request.form.get("act")
        if act == "bulk":   # ред: име;#hex;псевдоним1,псевдоним2
            n = 0
            for line in request.form.get("bulk", "").splitlines():
                p = [x.strip() for x in line.replace("\t", ";").split(";")]
                if len(p) >= 2 and p[0] and (clean_hex(p[1]) or p[1].lower() in ('multi', 'шарено', 'многоцветен')):
                    d.execute("INSERT INTO colors(name,hex,aliases,is_multi) VALUES(?,?,?,?) ON CONFLICT(name) DO UPDATE SET hex=excluded.hex, aliases=excluded.aliases, is_multi=excluded.is_multi",
                              (p[0], clean_hex(p[1]) or "#cccccc", p[2] if len(p) > 2 else None, 1 if p[1].lower() in ("multi", "шарено", "многоцветен") else 0)); n += 1
            flash(f"Записани цветове: {n}.")
        elif act == "save":
            h = clean_hex(request.form.get("hex"))
            if h:
                if request.form.get("id"):
                    d.execute("UPDATE colors SET name=?,hex=?,aliases=?,is_multi=? WHERE id=?", (request.form["name"], h, ",".join(dict.fromkeys(x.strip() for x in request.form.getlist("alias") if x.strip())), 1 if request.form.get("multi") else 0, request.form["id"]))
                else:
                    d.execute("INSERT OR REPLACE INTO colors(name,hex,aliases,is_multi) VALUES(?,?,?,?)", (request.form["name"], h, ",".join(dict.fromkeys(x.strip() for x in request.form.getlist("alias") if x.strip())), 1 if request.form.get("multi") else 0))
            else: flash("Невалиден цвят (очаква се напр. #d0202a).")
        elif act == "delete":
            d.execute("DELETE FROM colors WHERE id=?", (request.form["id"],))
        d.commit()
        return redirect(url_for("colors"))
    rows = d.execute("SELECT * FROM colors ORDER BY name").fetchall()
    res = make_resolver([(r["name"], r["hex"], r["aliases"]) for r in rows])
    unmatched = [(c, n) for c, n in d.execute("""SELECT color, COUNT(*) FROM materials WHERE color IS NOT NULL AND color!='' AND hex IS NULL AND color_id IS NULL
        GROUP BY color ORDER BY COUNT(*) DESC""") if not res(c)]
    return render_template("colors.html", rows=rows, unmatched=unmatched[:60], n_unmatched=len(unmatched))

# ---------- equivalents ----------
@app.route("/equivalents")
def equivalents_page():
    d = db()
    rows = d.execute("SELECT * FROM equivalents WHERE pair IS NOT NULL AND status=? ORDER BY pair, source_color, brand", (request.args.get("s", "suggested"),)).fetchall()
    art, first_id = {}, {}
    for m in d.execute("SELECT id, color, brand, code, link FROM materials WHERE category='seed bead' ORDER BY CASE WHEN pack_qty>0 THEN pack_price/pack_qty END"):
        first_id.setdefault(m["color"], m["id"])
        if m["link"]: art.setdefault((m["brand"], m["code"]), m["link"])
    pairs = {}
    for r in rows:   # редовете пазят кодовете на ДРУГИЯ продукт (source_color), така че групираме по source_color
        g = pairs.setdefault(r["pair"], {"note": r["note"], "sides": {}, "ids": first_id})
        g["sides"].setdefault(r["source_color"], []).append({"text": f'{r["brand"]} {r["code"]}', "url": art.get((r["brand"], r["code"]))})
    manual = d.execute("SELECT * FROM equivalents WHERE pair IS NULL ORDER BY color_key, brand").fetchall()
    n = dict(d.execute("SELECT status, COUNT(DISTINCT COALESCE(pair, id)) FROM equivalents GROUP BY status").fetchall())
    return render_template("equivalents.html", pairs=pairs, manual=manual, n=n, status=request.args.get("s", "suggested"))

@app.post("/equivalents/generate")
def equivalents_generate():
    n = equivalents.generate(db()); db().commit()
    flash(f"Нови предложения: {n}. Те са непроверени — потвърди или отхвърли всяко." if n else "Няма нови предложения.")
    return redirect(url_for("equivalents_page"))

def back():
    ref = (request.referrer or url_for("equivalents_page")).split("#")[0]
    anchor = request.form.get("anchor")
    return redirect(ref + ("#" + anchor if anchor else ""))

@app.post("/stock")
def stock_set():
    k, st = request.form["key"], request.form["status"]
    if st not in AV_LABEL: abort(400)
    d = db()
    if st == "out": d.execute("DELETE FROM stock WHERE key=?", (k,))
    else: d.execute("INSERT INTO stock(key,status) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET status=excluded.status", (k, st))
    d.commit()
    return back()

@app.post("/equivalents/pair/<action>")
def equivalents_pair(action):
    st = {"confirm": "confirmed", "reject": "rejected", "restore": "suggested"}.get(action) or abort(404)
    db().execute("UPDATE equivalents SET status=? WHERE pair=?", (st, request.form["pair"])); db().commit()
    return back()

@app.post("/equivalents/add")
def equivalents_add():
    f = request.form
    if f.get("color_key") and f.get("brand") and (f.get("code") or "").strip():
        db().execute("INSERT OR REPLACE INTO equivalents(color_key,brand,code,status,note) VALUES(?,?,?,'confirmed','добавен ръчно')",
                     (f["color_key"], f["brand"], f["code"].strip())); db().commit()
    return back()

@app.post("/equivalents/<int:id>/delete")
def equivalents_delete(id):
    db().execute("DELETE FROM equivalents WHERE id=?", (id,)); db().commit()
    return back()

# ---------- zodiac ----------
@app.route("/zodiac")
def zodiac():
    d = db()
    all_rows = [dict(r, sign_name=(r["sign"] or "").split("\n")[0] or None) for r in d.execute("SELECT * FROM zodiac_stones ORDER BY id")]
    defs = [("sign", "Зодия", "sign_name"), ("color", "Цвят", "color"), ("kind", "Вид", "kind"), ("metal", "Метал", "metal"), ("stone", "Камък", "stone")]
    sel = {p: set(request.args.getlist(p)) for p, _, _ in defs}
    val = lambda r, f: r[f] or NONE
    ok = lambda r, skip=None: all(not sel[p] or val(r, f) in sel[p] for p, _, f in defs if p != skip)
    hexes = {r[1]: r[2] for r in color_rows(d)}
    facets = []
    for p, label, f in defs:
        counts, first = {}, {}
        for i, r in enumerate(all_rows):
            v = val(r, f); first.setdefault(v, i)
            if ok(r, skip=p): counts[v] = counts.get(v, 0) + 1
        for v in sel[p]: counts.setdefault(v, 0)
        order = (lambda s: first.get(s, 0)) if p in ("sign", "color") else (lambda s: (s == NONE, s.lower()))
        opts = [{"value": v, "label": "(не е зададено)" if v == NONE else v, "count": counts[v], "checked": v in sel[p],
                 "hex": hexes.get(v.lower()) or hexes.get(v) if p == "color" else None} for v in sorted(counts, key=order)]
        if len(opts) > 1 or sel[p]: facets.append({"param": p, "label": label, "options": opts, "active": bool(sel[p]), "chips": p in CHIP_PARAMS})
    # налични продукти по вид камък И цвят (перли като „перла“)
    have = {}
    for cat, k, col, n in d.execute("SELECT category, kind, color, COUNT(*) FROM materials WHERE category IN ('stone','pearl') AND kind IS NOT NULL AND kind NOT LIKE 'Микс%' GROUP BY 1,2,3"):
        if cat == "pearl": have[("pearl", None, (col or "").lower())] = have.get(("pearl", None, (col or "").lower()), 0) + n
        else: have[("stone", k, (col or "").lower())] = n
    kinds = {k.lower(): k for c, k, _ in have if c == "stone"}
    def avail(name, color):
        n, col = (name or "").lower().strip(), (color or "").lower()
        pcol = "бяло" if col.startswith("бяло") else col   # перлите имат „Бяло“, зодиите „Бяло / прозрачно“
        if n in kinds: ks = [kinds[n]]
        else:
            hits = [k for k in kinds if k in n or n in k]
            ks = [kinds[max(hits, key=len)]] if hits else []
        if "перла" in n: ks = [None]
        for k in ks:
            c = "pearl" if k is None else "stone"
            cc = pcol if c == "pearl" else col
            if have.get((c, k, cc)): return (c, k, have[(c, k, cc)], pcol if c == "pearl" else color)
        return None
    def link(a):
        return "/materials?cat=%s" % a[0] + ("&kind=" + quote(a[1]) if a[1] else "") + "&color=" + quote(a[3])
    sign_info = {}
    for r in all_rows:
        sign_info.setdefault(r["sign_name"], r["sign"])
    glyph = dict(zip(["Овен", "Телец", "Близнаци", "Рак", "Лъв", "Дева", "Везни", "Скорпион", "Стрелец", "Козирог", "Водолей", "Риби"], "♈♉♊♋♌♍♎♏♐♑♒♓"))
    tiles = {}
    for r in all_rows:
        if not ok(r): continue
        t = tiles.setdefault(r["sign_name"], {"name": r["sign_name"], "glyph": glyph.get(r["sign_name"], "✦") + "\ufe0e",
                                              "meta": (r["sign"] or "").split("\n")[1:], "colors": {}})
        c = t["colors"].setdefault(r["color"], [])
        c.append(r)
    for t in tiles.values():
        out = []
        for color, crow in t["colors"].items():
            hx = hexes.get(color.lower()) or hexes.get(color.split("/")[0].strip().lower())
            slots, used, pool = [], set(), []
            for r in crow:  # основен, после алтернатива
                for nm in [r["stone"]] if r["stone"] else []: slots.append((nm, r))
                pool += [x.strip() for x in (r["harmonizing"] or "").split(",") if x.strip()]
            stones = []
            for nm, r in slots:
                a = avail(nm, color)
                if a:
                    if a[1:2] not in used: used.add(a[1:2]); stones.append({"name": nm, "n": a[2], "url": link(a), "metal": r["metal"], "kind": r["kind"]})
                    continue
                for cand in pool:  # замяна с хармонизиращ камък, който има продукти
                    b = avail(cand, color)
                    if b and b[1:2] not in used:
                        used.add(b[1:2]); stones.append({"name": cand, "n": b[2], "url": link(b), "metal": r["metal"], "kind": r["kind"], "was": nm}); break
            metals = []
            for st in stones:
                for m in (st["metal"],) if st["metal"] else ():
                    if m not in metals: metals.append(m)
            if stones: out.append({"color": color, "hex": hx, "stones": stones, "metals": metals})
        t["colors"] = out
    return render_template("zodiac.html", tiles=list(tiles.values()), facets=facets, any_filter=any(sel.values()), total=len(sign_info), reset_url="/zodiac", active=active_filters(request.args, facets, "/zodiac"))

# ---------- import ----------
@app.route("/export.xlsx")
def export_xlsx():
    import tempfile
    from flask import send_file
    d = db(); d.commit()
    with tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False) as tf: pass
    fullbackup.export(d, tf.name)
    return send_file(tf.name, as_attachment=True, download_name=f"stitchgrid-export-{datetime.date.today().isoformat()}.xlsx")

@app.route("/import", methods=["GET", "POST"])
def import_sheet():
    files = sorted(os.path.basename(p) for p in glob.glob("/import/*.xlsx"))
    if request.method == "POST":
        up = request.files.get("upload"); tmp = None
        if up and up.filename:   # файл от произволно място на компютъра
            import tempfile
            if not up.filename.lower().endswith(".xlsx"): flash("Само .xlsx файлове."); return redirect(url_for("import_sheet"))
            with tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False) as tf: up.save(tf.name); tmp = tf.name
            path = tmp
        else:
            path = os.path.join("/import", os.path.basename(request.form.get("file", "")))
        try:
            if fullbackup.is_backup(path):
                counts = fullbackup.restore(db(), path)
                flash("Възстановено от пълен експорт: " + ", ".join(f"{k}: {v}" for k, v in counts.items()))
                return redirect(url_for("import_sheet"))
            counts = importer.run(db(), path); db().commit()
            flash("Импортирано: " + ", ".join(f"{CAT_BG.get(k, k)}: {v}" for k, v in counts.items()))
        except Exception as e:
            db().rollback(); flash(f"Неуспешен импорт: {e}")
        finally:
            if tmp: os.remove(tmp)
        return redirect(url_for("import_sheet"))
    return render_template("import.html", files=files)

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8080, debug=bool(os.environ.get("FLASK_DEBUG")))
