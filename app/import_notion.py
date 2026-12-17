"""Еднократен импорт на Notion експорта „Бижута“ (папка assets) в таблицата models.
Употреба:  python3 import_notion.py <assets_dir> <data_dir>
Повторно пускане не дублира: моделите се разпознават по номера (models.num)."""
import sys, os, re, glob, json, shutil, sqlite3, uuid, urllib.request
from urllib.parse import unquote

UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/124 Safari/537.36"
SCHEMES = {6: "https://www.pinterest.com/pin/670191988354167411/"}   # номер на модел -> линк към схема

def http(url, final=False):
    r = urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=25)
    return r.geturl() if final else r.read()

def norm(u):
    """pin.it -> https://www.pinterest.com/pin/ID/ ; линк без схема -> https://"""
    u = (u or "").strip()
    if not u: return None
    if not u.startswith("http"): u = "https://" + u
    if "pin.it/" in u:
        try:
            m = re.search(r"/pin/(\d+)", http(u, True))
            if m: return f"https://www.pinterest.com/pin/{m.group(1)}/"
        except Exception as e: print("  pin.it не се резолва:", u, e)
    return u

def parse(path):
    lines = open(path, encoding="utf-8").read().split("\n")
    name = lines[0].lstrip("# ").strip(); p = {}
    for l in lines[1:]:
        m = re.match(r"^([^:\n]+): ?(.*)$", l)
        if m: p[m.group(1)] = m.group(2).strip()
    return name, p

def main(assets, data):
    photos = os.path.join(data, "photos"); os.makedirs(photos, exist_ok=True)
    c = sqlite3.connect(os.path.join(data, "stitchgrid.db"), timeout=60); c.execute("PRAGMA foreign_keys=ON")
    cols = [r[1] for r in c.execute("PRAGMA table_info(models)")]
    for col, typ in (("num", "INTEGER"), ("video_url", "TEXT"), ("pin_url", "TEXT"), ("scheme_url", "TEXT"), ("mats", "TEXT"), ("extra", "TEXT")):
        if col not in cols: c.execute(f"ALTER TABLE models ADD COLUMN {col} {typ}")
    have = {r[0] for r in c.execute("SELECT num FROM models WHERE num IS NOT NULL")}
    added = 0
    for f in sorted(glob.glob(os.path.join(assets, "*.md"))):
        if "Бижута" in os.path.basename(f): continue
        name, p = parse(f); num = int(re.match(r"\d+", name).group())
        if num in have: continue
        extra = {}
        for k in ("обеци", "Обеци 1", "Обеци 2", "Колие"):
            v = re.sub(r"\[(.*?)\]\(.*?\)", r"\1", p.get(k, "")).strip()
            if v.startswith("http"): extra[k[0].upper() + k[1:]] = norm(v)
        video, pin = norm(p.get("Линк")), norm(p.get("Pinterest"))
        if video and "pinterest." in video:      # Pinterest линкът не е видео: пази се като пин
            pin, video = pin or video, None
        mats = ", ".join(x.strip() for x in p.get("материали", "").split(",") if x.strip())
        mid = c.execute("INSERT INTO models(name,num,video_url,pin_url,scheme_url,mats,extra) VALUES(?,?,?,?,?,?,?)",
            (name, num, video, pin, SCHEMES.get(num), mats or None,
             json.dumps(extra, ensure_ascii=False) if extra else None)).lastrowid
        fm = unquote(p.get("Files & media", "")); fn = None
        try:
            if fm.startswith("http"):
                fn = uuid.uuid4().hex + os.path.splitext(fm)[1]; open(os.path.join(photos, fn), "wb").write(http(fm))
            elif fm and os.path.exists(os.path.join(assets, fm)):
                fn = uuid.uuid4().hex + os.path.splitext(fm)[1].lower(); shutil.copy(os.path.join(assets, fm), os.path.join(photos, fn))
        except Exception as e: print("  снимка:", num, e); fn = None
        if fn: c.execute("INSERT INTO photos(filename,model_id) VALUES(?,?)", (fn, mid))
        added += 1; print(num, "ok", "" if fn else "(без снимка)")
    c.commit(); print("добавени:", added)

if __name__ == "__main__": main(sys.argv[1], sys.argv[2])
