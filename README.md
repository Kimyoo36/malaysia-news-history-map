# Malaysia News History Map

An interactive **Malaysia-only** web map of Malaysia (Peninsular Malaysia, Sabah, and Sarawak) backed by its own SQL database (SQLite for development, PostgreSQL for production) with **Dual-Map exploration** (**160 Districts / Daerah** & **16 States / Negeri**), **13 categories in 3 groups**, news photos, and an **automatic 15-minute live news import pipeline**.

## Highlights
- **Dual Interactive Map Switcher (Daerah & Negeri)**:
  - **Districts (Daerah) Map**: Explore all **160 official DOSM districts** (e.g. *Ulu Selangor / Hulu Selangor*, *Melaka Tengah / Ayer Keroh*, *Petaling*, *Klang*, *Keningau*) with district hover tooltips, weather badges, and clustered pins.
  - **States (Negeri) Map**: Switch to all **16 official DOSM states & federal territories** (*Kedah*, *Terengganu*, *Selangor*, *Melaka*, *Johor*, *Sabah*, *Sarawak*, etc.) with clean state outlines, state-level trending, category breakdown, and 1-click drill-down chips into every district.
- **Strict Malaysia-Only News Policy**:
  - Automatic Malaysia-only relevance gate (`backend/location_matcher.py`) blocks global/foreign wire stories, foreign datelines, and non-Malaysian topics before storage (excluded from both the map and Admin queues).
- **13 Categories in 3 Groups + Secondary Tags**:
  - **Group A (General news)**: Sports, Crime, Entrepreneurship, Politics, Education, Environment, Other.
  - **Group B (Food and lifestyle)**: Lifestyle / Culture, Food & Drink / Dining, Health & Wellness.
  - **Group C (Entertainment and features)**: Entertainment / Pop Culture, Business, Human Interest / Odd News.
  - Every article has 1 primary category (fixed WCAG AA color + unique color-blind-safe SVG pin icon) and up to 2 secondary tags, plus a **Food only** quick toggle and **Primary category only** filter.
- **Own SQL Database (`1,000+` News Archive & Full-Text Search)**:
  - 9 SQLAlchemy tables (`districts`, `category_groups`, `categories`, `news`, `news_tags`, `views`, `searches`, `weather_cache`, `import_log`) with SQLite FTS5 / PostgreSQL GIN full-text indexing for `< 300ms` search & filtering.
  - Privacy-first anonymous `views` and `searches` tables (no names, emails, or IP addresses stored).
- **Automatic Place Reader, News Photos & Live 15-Minute Updates**:
  - Background scheduler pulls real Malaysian news every 15 minutes from Malaysian RSS feeds + GDELT (`backend/importer.py`), reads article headlines/bodies to auto-detect Malaysian places via gazetteer + OpenStreetMap Nominatim + DOSM Point-in-Polygon (`backend/geo_reader.py`), and extracts article photos (`og:image` / RSS media).
  - Unlocated Malaysian articles are auto-routed to the **Owner Admin Dashboard (`/admin`)** in a **date-sortable table** so the owner can assign a district and accept them onto the live map in one click.
  - Instant browser updates via **Server-Sent Events (`/api/stream`)** and **30-second live sync (`/api/news/since`)**.
- **Trending Now Sidebar (4 Sections) & Weather-Based UI Theme**:
  - **Most read** (`24h`/`7d`/`30d`), **Popular searches** (offensive & PII filtered), **Rising**, and **Latest updates** (`24h`), scoped to **All Malaysia**, **Selected District**, or **Selected State (Negeri)**.
  - Live Open-Meteo weather cached 15 min per district, adaptive WCAG AA day/night themes, and toggleable ambient weather FX.

## Quick Start (Development — SQLite)

```bash
pip install -r requirements.txt
python scripts/seed_db.py         # Seeds 160 districts, 13 categories & 1,170 sample articles
python scripts/run_live_import.py # Optional: pull live Malaysia-only news + photos immediately
python app.py                     # Starts server + 15-min live scheduler at http://127.0.0.1:8000
```

- **Interactive Map**: `http://127.0.0.1:8000/`
- **Owner Admin Dashboard** (date-sortable rejected news table, low-confidence review, coverage stats & import logs): `http://127.0.0.1:8000/admin`

## Running Verification Tests

```bash
python tests/test_api.py
```

## Production Database (PostgreSQL)

```bash
pip install psycopg2-binary
set DATABASE_URL=postgresql://user:password@localhost:5432/malaysia_news
python scripts/seed_db.py
python app.py
```

## Importing Real News (CSV or JSON)

```bash
python scripts/import_news.py data/sample_import.csv --dry-run
python scripts/import_news.py data/sample_import.csv
python scripts/import_news.py data/sample_import.json
```
