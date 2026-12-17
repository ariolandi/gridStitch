"""Прикача снимка от произволна страница към материал:  python attach_photo.py <material_id[,id2]> <url_на_страницата>
Ползва същите проверки като fetch_photos (публичен адрес, magic bytes, размер)."""
import os, sys, sqlite3, hashlib, urllib.parse
import fetch_photos as F
ids = [int(x) for x in sys.argv[1].split(",")]; page = sys.argv[2]
blob, ext, img = F.fetch_one(page)
db = sqlite3.connect(os.path.join(F.DATA, "stitchgrid.db"), timeout=60)
host = urllib.parse.urlparse(page).hostname
for mid in ids:
    name = f"mat_{mid}_{hashlib.sha1(blob).hexdigest()[:8]}.{ext}"
    open(os.path.join(F.PHOTOS, name), "wb").write(blob)
    db.execute("INSERT INTO photos(filename,caption,material_id) VALUES(?,?,?)", (name, "снимка от " + host + " (същият код)", mid))
    db.execute("INSERT OR REPLACE INTO photo_fetch(material_id,status,detail) VALUES(?,?,?)", (mid, "ok", img[:200]))
    print(mid, name, len(blob))
db.commit()
