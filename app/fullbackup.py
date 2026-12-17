"""Пълен експорт на базата в Excel и възстановяване от него (round-trip).
Всяка таблица е отделен лист (име на таблицата, заглавия = колони, id-тата се запазват).
Клетките в Excel са до 32 767 знака: по-дългите стойности (напр. схемите) се разцепват в колони `колона#2`, `колона#3`…
Снимките (файловете) не са в Excel – копират се отделно с папката data/photos."""
import re, datetime
import openpyxl

MARK = "_stitchgrid"
LIMIT = 30000
_bad = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")

def tables(db):
    return [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY rowid")]

def export(db, path):
    wb = openpyxl.Workbook(); ws = wb.active; ws.title = MARK
    ws.append(["stitchGrid пълен експорт", datetime.datetime.now().strftime("%Y-%m-%d %H:%M")])
    ws.append(["Възстановява се през страница Импорт. Всеки лист е таблица; не променяй имената на листовете и заглавията."])
    ws.append(["Снимките (data/photos) не са в този файл – копирай папката отделно."])
    for t in tables(db):
        cur = db.execute(f'SELECT * FROM "{t}"'); cols = [d[0] for d in cur.description]; rows = cur.fetchall()
        extra = 0   # най-много допълнителни колони за дълги текстове
        for r in rows:
            for v in r:
                if isinstance(v, str) and len(v) > LIMIT: extra = max(extra, (len(v) - 1) // LIMIT)
        sh = wb.create_sheet(t)
        head = list(cols)
        for i, c in enumerate(cols):
            pass
        long_cols = [i for i, c in enumerate(cols) if any(isinstance(r[i], str) and len(r[i]) > LIMIT for r in rows)]
        for i in long_cols: head += [f"{cols[i]}#{k}" for k in range(2, extra + 2)]
        sh.append(head)
        for r in rows:
            out = []
            for v in r: out.append(_cell(v if not (isinstance(v, str) and len(v) > LIMIT) else v[:LIMIT]))
            for i in long_cols:
                v = r[i] if isinstance(r[i], str) else ""
                out += [_cell(v[k * LIMIT:(k + 1) * LIMIT] or None) for k in range(1, extra + 1)]
            sh.append(out)
        for row in sh.iter_rows(min_row=2):
            for c in row:
                if isinstance(c.value, str): c.data_type = "s"   # низ, започващ с „=“, да не стане формула
        sh.freeze_panes = "A2"
    wb.save(path)

def _cell(v):
    if isinstance(v, bytes): return None
    if isinstance(v, str): return _bad.sub("", v)
    return v

def is_backup(path):
    try: return MARK in openpyxl.load_workbook(path, read_only=True).sheetnames
    except Exception: return False

def restore(db, path):
    """Замества съдържанието на всички таблици, които са листове във файла. -> {таблица: брой редове}"""
    wb = openpyxl.load_workbook(path, read_only=True)
    have = set(tables(db)); counts = {}
    db.commit(); db.execute("PRAGMA foreign_keys=OFF")
    try:
        for name in wb.sheetnames:
            if name not in have: continue
            rows = list(wb[name].iter_rows(values_only=True))
            if not rows: continue
            head = [h for h in rows[0]]
            dbcols = [r[1] for r in db.execute(f'PRAGMA table_info("{name}")')]
            base = [(i, h) for i, h in enumerate(head) if h in dbcols]
            parts = {}   # колона -> [индекси на допълнителните части по ред]
            for i, h in enumerate(head):
                m = re.match(r"^(.*)#(\d+)$", str(h or ""))
                if m and m.group(1) in dbcols: parts.setdefault(m.group(1), []).append((int(m.group(2)), i))
            ins = f'INSERT INTO "{name}"(' + ",".join(f'"{h}"' for _, h in base) + ") VALUES(" + ",".join("?" * len(base)) + ")"
            db.execute(f'DELETE FROM "{name}"'); n = 0
            for r in rows[1:]:
                if all(v is None for v in r): continue
                vals = []
                for i, h in base:
                    v = r[i] if i < len(r) else None
                    if h in parts:
                        v = (v or "") + "".join((r[j] or "") for _, j in sorted(parts[h]) if j < len(r)) or None
                    vals.append(v)
                db.execute(ins, vals); n += 1
            counts[name] = n
        db.commit()
    except Exception:
        db.rollback(); raise
    finally:
        db.execute("PRAGMA foreign_keys=ON")
    return counts
