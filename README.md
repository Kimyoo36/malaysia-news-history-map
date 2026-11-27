# Malaysia News History Map

An interactive **Malaysia-only** web map of Malaysia (Peninsular Malaysia, Sabah, and Sarawak) backed by its own SQL database (SQLite for development, PostgreSQL for production) with **Dual-Map exploration** (**160 Districts / Daerah** & **16 States / Negeri**), **Top Places (Tourism, Food & Culture)**, **14 bilingual categories**, **Researcher Tools**, and an **automatic 15-minute live news import pipeline**.

## Highlights
- **Dual Interactive Map Switcher (Daerah & Negeri)**:
  - **Districts (Daerah) Map**: Explore all **160 official DOSM districts** (*Ulu Selangor / Hulu Selangor*, *Melaka Tengah / Ayer Keroh*, *Petaling*, *Klang*, *Keningau*, etc.) with hover weather tooltips and dominant-category clustered pins.
  - **States (Negeri) Map**: Switch to all **16 official DOSM states & federal territories** (*Kedah*, *Terengganu*, *Selangor*, *Melaka*, *Johor*, *Sabah*, *Sarawak*, etc.) with clean state outlines, state-level trending, and 1-click drill-down chips into every district.
- **Curated Top Places Layer & Tab (`★ Top Places`)**:
  - Dedicated `places` table with **59+ highly rated Malaysian Tourism, Food, and Culture & Heritage destinations** spanning **all 16 states & federal territories**.
  - Toggleable `★ Top Places` star pins directly on the map plus a dedicated **Top Places** tab inside every District & Negeri panel (with star ratings, highlights, best time to visit, zoom-to-pin, and **"Related local news"** filtering).
- **13 Bilingual Categories (EN + Bahasa Melayu) in 3 Groups + Secondary Tags**:
  - **Group A (General news)**: Sports, **Transport & Infrastructure**, Entrepreneurship, Education, Environment, Other.
  - **Group B (Food, lifestyle & tourism)**: Lifestyle / Culture, Food & Drink / Dining, Health & Wellness, **Tourism & Heritage**.
  - **Group C (Entertainment and features)**: Entertainment / Pop Culture, Business, Human Interest / Odd News.
  - Bilingual English + Bahasa Melayu feeds (*Malay Mail*, *Free Malaysia Today*, *FMT Bahasa*, *Utusan Malaysia*, *Kosmo!*, *The Vibes*, *The Borneo Post*, *Daily Express*, and *GDELT EN + BM*) with strict **Malaysia-only**, **No-Politics**, and **No-Crime** filtering.
- **Researcher Tools**:
  - **5-Year Timeline Trend Chart** inside the side panel (`/api/timeline`) showing yearly volume across 2021–2026.
  - **1-Click CSV & JSON Export** (`/api/export?format=csv|json`) respecting all active filters, search queries, and selected Daerah/Negeri.
  - **Local Research Bookmarks (`★ Saved`)** stored privately in browser `localStorage`.
  - **Shareable URL State** (`/?map=state&state=Kedah&tab=places&q=...`).
- **Own SQL Database (10 Tables + Full-Text Search) & Protected Owner Admin (`/admin`)**:
  - 10 SQLAlchemy tables (`districts`, `category_groups`, `categories`, `news`, `news_tags`, `views`, `searches`, `weather_cache`, `import_log`, `places`) with SQLite FTS5 / PostgreSQL GIN indexing.
  - Password-protected Owner Admin Dashboard (`/admin`, signed HttpOnly cookie, configurable via `ADMIN_PASSWORD`) with date-sortable rejected news review, low-confidence classification review, coverage analytics, and live import logs.

## Quick Start (Development — SQLite)

```bash
pip install -r requirements.txt
python scripts/seed_db.py         # Seeds 160 districts, 14 categories & sample archive
python scripts/seed_places.py     # Seeds curated Tourism, Food & Culture Top Places
python scripts/run_live_import.py # Pull live EN + BM Malaysia-only news + photos
python scripts/backfill_history.py # Optional: backfill real 2022-2025 Malaysia history
python app.py                     # Starts server at http://127.0.0.1:8000
```

- **Interactive Map**: `http://127.0.0.1:8000/`
- **Owner Admin Dashboard**: `http://127.0.0.1:8000/admin` (default dev password: `malaysia2026` — override with `ADMIN_PASSWORD` env var; see `.env.example`)

## Running Verification Tests

```bash
python tests/test_api.py
```

## Production Deployment (Docker / Render / PostgreSQL)

Ready-to-deploy configs are included (`Dockerfile`, `Procfile`, `render.yaml`, `.env.example`):

```bash
docker build -t malaysia-news-map .
docker run -p 8000:8000 \
  -e DATABASE_URL=postgresql://user:pass@host:5432/malaysia_news \
  -e ADMIN_PASSWORD=your-strong-password \
  -e COOKIE_SECRET=your-long-random-secret \
  malaysia-news-map
```
