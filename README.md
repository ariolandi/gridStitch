# stitchGrid
Flask + SQLite app (Docker) for beading materials, models and their photos.

    docker compose up -d --build     # http://localhost:8080

- Data (SQLite DB + photos) lives in `./data`; back up that folder.
- To load the price sheet: download it as .xlsx, put it in `./import`, open /import.
- Direct DB access: `sqlite3 data/stitchgrid.db` (or any SQLite GUI).
