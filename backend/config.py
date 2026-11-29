"""Application configuration (SQLite for dev, PostgreSQL for prod, 13 categories in 3 groups)."""
from datetime import date, datetime, timedelta, timezone
import os
from pathlib import Path
from typing import Tuple

ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT_DIR / "data"
STATIC_DIR = ROOT_DIR / "static"
GEOJSON_PATH = DATA_DIR / "malaysia_districts.geojson"
STATES_GEOJSON_PATH = DATA_DIR / "malaysia_states.geojson"

DEFAULT_SQLITE_PATH = DATA_DIR / "malaysia_news.db"
DATABASE_URL = os.environ.get(
    "DATABASE_URL",
    f"sqlite:///{DEFAULT_SQLITE_PATH.as_posix()}",
)

if DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = DATABASE_URL.replace("postgres://", "postgresql://", 1)

HOST = os.environ.get("HOST", "127.0.0.1")
PORT = int(os.environ.get("PORT", "8000"))

# Admin authentication (override ADMIN_PASSWORD & COOKIE_SECRET in production .env)
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "malaysia2026")
COOKIE_SECRET = os.environ.get("COOKIE_SECRET", "my-news-map-dev-cookie-secret-change-in-prod-9f4e2a")

MY_TZ = timezone(timedelta(hours=8))


def get_rolling_5yr_window() -> Tuple[date, date]:
    """Rolling 5-year archive window that advances automatically every day."""
    today = datetime.now(MY_TZ).date()
    try:
        five_years_ago = today.replace(year=today.year - 5)
    except ValueError:
        five_years_ago = today.replace(year=today.year - 5, day=28)
    return five_years_ago, today


# Malaysia geographic bounding box (Peninsular, Sabah, Sarawak, Labuan)
MALAYSIA_LAT_MIN = 0.7
MALAYSIA_LAT_MAX = 7.6
MALAYSIA_LON_MIN = 99.5
MALAYSIA_LON_MAX = 119.5

# Weather cache TTL (15 minutes)
WEATHER_CACHE_TTL_MINUTES = 15

# Automatic live news import interval (15 minutes)
LIVE_IMPORT_INTERVAL_MINUTES = int(os.environ.get("LIVE_IMPORT_INTERVAL_MINUTES", "15"))

# Classification confidence threshold below which items are flagged for admin review
LOW_CONFIDENCE_THRESHOLD = 0.55

# Configured Malaysian live news & lifestyle/food sources (RSS feeds + GDELT Doc 2.0 API)
# Each source is isolated: one failing or slow source never stops the others.
LIVE_IMPORT_SOURCES = [
    {
        "name": "Malay Mail (Malaysia RSS)",
        "type": "rss",
        "source_name": "Malay Mail",
        "url": "https://www.malaymail.com/feed/rss/malaysia",
    },
    {
        "name": "Malay Mail (Eat/Drink RSS)",
        "type": "rss",
        "source_name": "Malay Mail Eat/Drink",
        "url": "https://www.malaymail.com/feed/rss/eat-drink",
    },
    {
        "name": "Malay Mail (Life RSS)",
        "type": "rss",
        "source_name": "Malay Mail Life",
        "url": "https://www.malaymail.com/feed/rss/life",
    },
    {
        "name": "Malay Mail (Money RSS)",
        "type": "rss",
        "source_name": "Malay Mail Money",
        "url": "https://www.malaymail.com/feed/rss/money",
    },
    {
        "name": "Malay Mail (Sports RSS)",
        "type": "rss",
        "source_name": "Malay Mail Sports",
        "url": "https://www.malaymail.com/feed/rss/sports",
    },
    {
        "name": "Malay Mail (Showbiz RSS)",
        "type": "rss",
        "source_name": "Malay Mail Showbiz",
        "url": "https://www.malaymail.com/feed/rss/showbiz",
    },
    {
        "name": "Malay Mail (Tech RSS)",
        "type": "rss",
        "source_name": "Malay Mail Tech",
        "url": "https://www.malaymail.com/feed/rss/tech-gadgets",
    },
    {
        "name": "Free Malaysia Today (Nation RSS)",
        "type": "rss",
        "source_name": "Free Malaysia Today",
        "url": "https://www.freemalaysiatoday.com/category/nation/feed/",
    },
    {
        "name": "Free Malaysia Today (Lifestyle RSS)",
        "type": "rss",
        "source_name": "FMT Lifestyle",
        "url": "https://www.freemalaysiatoday.com/category/leisure/feed/",
    },
    {
        "name": "The Borneo Post (RSS)",
        "type": "rss",
        "source_name": "The Borneo Post",
        "url": "https://www.theborneopost.com/feed/",
    },
    {
        "name": "Daily Express Sabah (RSS)",
        "type": "rss",
        "source_name": "Daily Express",
        "url": "https://www.dailyexpress.com.my/rss/news/",
    },
    {
        "name": "FMT Bahasa Tempatan (BM RSS)",
        "type": "rss",
        "source_name": "FMT Bahasa",
        "url": "https://www.freemalaysiatoday.com/category/bahasa/tempatan/feed/",
    },
    {
        "name": "Utusan Malaysia (BM RSS)",
        "type": "rss",
        "source_name": "Utusan Malaysia",
        "url": "https://www.utusan.com.my/feed/",
    },
    {
        "name": "Kosmo! (BM RSS)",
        "type": "rss",
        "source_name": "Kosmo!",
        "url": "https://www.kosmo.com.my/feed/",
    },
    {
        "name": "The Vibes (Malaysia RSS)",
        "type": "rss",
        "source_name": "The Vibes",
        "url": "https://www.thevibes.com/rss/news",
    },
    {
        "name": "GDELT Malaysia News API (EN)",
        "type": "gdelt",
        "source_name": "GDELT Malaysia",
        "url": "https://api.gdeltproject.org/api/v2/doc/doc",
        "gdelt_query": '(Malaysia OR Sabah OR Sarawak OR Selangor OR Johor OR Penang OR Perak OR Kedah OR Kelantan OR Terengganu OR Pahang OR Melaka OR "Kuala Lumpur" OR Putrajaya) sourcecountry:MY sourcelang:english',
    },
    {
        "name": "GDELT Malaysia News API (BM)",
        "type": "gdelt",
        "source_name": "GDELT Malaysia BM",
        "url": "https://api.gdeltproject.org/api/v2/doc/doc",
        "gdelt_query": '(Malaysia OR Sabah OR Sarawak OR Selangor OR Johor OR Perak OR Kedah OR Kelantan OR Terengganu OR Pahang OR Melaka OR "Kuala Lumpur" OR Putrajaya) sourcecountry:MY sourcelang:malay',
    },
]

# 3 Category Groups
CATEGORY_GROUPS = [
    {"name": "General news", "sort_order": 1},
    {"name": "Food and lifestyle", "sort_order": 2},
    {"name": "Entertainment and features", "sort_order": 3},
]

# 13 Categories with fixed WCAG AA colors (>= 4.5:1 with white text) and unique icon shapes
CATEGORIES = [
    # Group A: General news
    {
        "name": "Sports",
        "group": "General news",
        "color": "#15803D",
        "icon": "trophy",
        "description": "Local athletics, football, badminton, marathons, and district sports.",
    },
    {
        "name": "Transport & Infrastructure",
        "group": "General news",
        "color": "#4338CA",
        "icon": "train",
        "description": "Highways, rail (LRT/MRT/ETS/RTS/ECRL), airports, ports, bridges, roads, and public infrastructure upgrades.",
    },
    {
        "name": "Entrepreneurship",
        "group": "General news",
        "color": "#7C3AED",
        "icon": "rocket",
        "description": "Startups, small business, founders, incubators, and funding.",
    },
    {
        "name": "Education",
        "group": "General news",
        "color": "#0E7490",
        "icon": "book",
        "description": "Schools, universities, libraries, STEM outreach, and TVET.",
    },
    {
        "name": "Environment",
        "group": "General news",
        "color": "#047857",
        "icon": "leaf",
        "description": "Floods, rivers, forests, mangroves, wildlife, and climate resilience.",
    },
    {
        "name": "Other",
        "group": "General news",
        "color": "#4B5563",
        "icon": "pin",
        "description": "Local community heritage, transit upgrades, and civic stories.",
    },
    # Group B: Food and lifestyle
    {
        "name": "Lifestyle / Culture",
        "group": "Food and lifestyle",
        "color": "#A21CAF",
        "icon": "sparkles",
        "description": "Dining trends, viral food videos (mukbang), cultural food traditions, restaurant reviews.",
    },
    {
        "name": "Food & Drink / Dining",
        "group": "Food and lifestyle",
        "color": "#C2410C",
        "icon": "utensils",
        "description": "Recipes, local eateries, street food, hawker guides, and culinary trails.",
    },
    {
        "name": "Health & Wellness",
        "group": "Food and lifestyle",
        "color": "#0F766E",
        "icon": "heart",
        "description": "Nutrition, diets, superfoods, and reported findings on ingredients (informational only).",
    },
    {
        "name": "Tourism & Heritage",
        "group": "Food and lifestyle",
        "color": "#0369A1",
        "icon": "compass",
        "description": "Local attractions, islands, heritage sites, eco-tourism, cultural festivals, and Visit Malaysia highlights.",
    },
    # Group C: Entertainment and features
    {
        "name": "Entertainment / Pop Culture",
        "group": "Entertainment and features",
        "color": "#BE185D",
        "icon": "star",
        "description": "Celebrity dining, food reality shows, and viral social media food challenges.",
    },
    {
        "name": "Business",
        "group": "Entertainment and features",
        "color": "#1E3A8A",
        "icon": "briefcase",
        "description": "Restaurant chains, food inflation, consumer spending, and the F&B industry.",
    },
    {
        "name": "Human Interest / Odd News",
        "group": "Entertainment and features",
        "color": "#A16207",
        "icon": "smile",
        "description": "Unusual stories, competitive eating contests, world records, and quirky local feats.",
    },
]

# Food-related category sets for the "Food only" quick toggle
FOOD_PRIMARY_CATEGORIES = {
    "Food & Drink / Dining",
    "Lifestyle / Culture",
    "Health & Wellness",
}

FOOD_EXTENDED_CATEGORIES = {
    "Business",
    "Human Interest / Odd News",
}
