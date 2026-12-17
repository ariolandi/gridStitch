CREATE TABLE IF NOT EXISTS shops(
  id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL, website TEXT, country TEXT,
  region TEXT, offers TEXT, status TEXT, notes TEXT);
CREATE TABLE IF NOT EXISTS materials(
  id INTEGER PRIMARY KEY,
  category TEXT NOT NULL,          -- seed bead | stone | pearl | steel
  kind TEXT,                       -- stone name / pearl type / ...
  brand TEXT, code TEXT, color TEXT, shape TEXT, size TEXT,
  shop_id INTEGER REFERENCES shops(id) ON DELETE SET NULL,
  pack_price REAL, pack_qty REAL, link TEXT, origin TEXT,
  checked_on TEXT, notes TEXT,
  source TEXT DEFAULT 'manual');
CREATE TABLE IF NOT EXISTS models(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, description TEXT,
  created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS model_materials(
  model_id INTEGER REFERENCES models(id) ON DELETE CASCADE,
  material_id INTEGER REFERENCES materials(id) ON DELETE CASCADE,
  qty REAL, note TEXT, PRIMARY KEY(model_id, material_id));
CREATE TABLE IF NOT EXISTS photos(
  id INTEGER PRIMARY KEY, filename TEXT NOT NULL, caption TEXT,
  model_id INTEGER REFERENCES models(id) ON DELETE CASCADE,
  material_id INTEGER REFERENCES materials(id) ON DELETE CASCADE,
  created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS zodiac_stones(
  id INTEGER PRIMARY KEY, sign TEXT, color TEXT, kind TEXT, stone TEXT,
  harmonizing TEXT, metal TEXT);
CREATE TABLE IF NOT EXISTS gallery(
  id INTEGER PRIMARY KEY, source_url TEXT, pin_hash TEXT UNIQUE, filename TEXT NOT NULL,
  title TEXT, created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS gallery_materials(
  gallery_id INTEGER REFERENCES gallery(id) ON DELETE CASCADE,
  material_id INTEGER REFERENCES materials(id) ON DELETE CASCADE,
  qty REAL, note TEXT, PRIMARY KEY(gallery_id, material_id));
CREATE TABLE IF NOT EXISTS schemes(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, description TEXT,
  created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS scheme_materials(
  scheme_id INTEGER REFERENCES schemes(id) ON DELETE CASCADE,
  material_id INTEGER REFERENCES materials(id) ON DELETE CASCADE,
  role TEXT, position INTEGER DEFAULT 0, PRIMARY KEY(scheme_id, material_id));
CREATE TABLE IF NOT EXISTS scheme_gallery(
  scheme_id INTEGER REFERENCES schemes(id) ON DELETE CASCADE,
  gallery_id INTEGER REFERENCES gallery(id) ON DELETE CASCADE,
  PRIMARY KEY(scheme_id, gallery_id));
CREATE TABLE IF NOT EXISTS colors(
  id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL, hex TEXT NOT NULL, aliases TEXT);
CREATE TABLE IF NOT EXISTS equivalents(
  id INTEGER PRIMARY KEY, color_key TEXT NOT NULL, brand TEXT NOT NULL, code TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'suggested',   -- suggested | confirmed | rejected
  pair TEXT, source_color TEXT, note TEXT, created TEXT DEFAULT CURRENT_TIMESTAMP,
  UNIQUE(color_key, brand, code));
CREATE TABLE IF NOT EXISTS photo_fetch(
  material_id INTEGER PRIMARY KEY REFERENCES materials(id) ON DELETE CASCADE,
  status TEXT NOT NULL, detail TEXT, at TEXT DEFAULT CURRENT_TIMESTAMP);

CREATE TABLE IF NOT EXISTS stock(          -- моята физическа наличност (по бранд/код/размер); липсва = неналично
  key TEXT PRIMARY KEY, status TEXT NOT NULL CHECK(status IN ('in','order','out')));
CREATE TABLE IF NOT EXISTS model_variants(
  id INTEGER PRIMARY KEY, model_id INTEGER NOT NULL REFERENCES models(id) ON DELETE CASCADE,
  name TEXT NOT NULL, note TEXT, position INTEGER DEFAULT 0, created TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS variant_materials(
  variant_id INTEGER REFERENCES model_variants(id) ON DELETE CASCADE,
  material_id INTEGER REFERENCES materials(id) ON DELETE CASCADE,
  qty REAL, note TEXT, PRIMARY KEY(variant_id, material_id));
CREATE TABLE IF NOT EXISTS favorites(
  kind TEXT NOT NULL, key TEXT NOT NULL, created TEXT DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY(kind, key));  -- kind: model | material
CREATE TABLE IF NOT EXISTS patterns(
  id INTEGER PRIMARY KEY, title TEXT NOT NULL DEFAULT 'Нова схема', data TEXT, thumb TEXT, pages INTEGER DEFAULT 1,
  created TEXT DEFAULT CURRENT_TIMESTAMP, updated TEXT DEFAULT CURRENT_TIMESTAMP);

CREATE TABLE IF NOT EXISTS stock_qty(key TEXT PRIMARY KEY, qty INTEGER NOT NULL DEFAULT 0);   -- налични бройки (само стоманени елементи), същият ключ като stock
