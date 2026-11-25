"""Smart automatic news place reader:
1. Reads article title, summary, and (when needed) fetches the full article lead text.
2. Extracts Malaysian newspaper datelines & toponym phrases (Kampung, Sungai, Jalan, Taman, etc.).
3. Geocodes candidate places within Malaysia via OpenStreetMap Nominatim (cached locally).
4. Maps (lat, lon) to the exact official DOSM district using Point-in-Polygon on malaysia_districts.geojson.
5. Detects purely foreign/international wire stories (e.g. Shenzhen, Riyadh, Spanish vote).
"""
import json
import math
from pathlib import Path
import re
import threading
import time
from typing import Any, Dict, List, Optional, Set, Tuple
from urllib.parse import urljoin

from bs4 import BeautifulSoup
import requests
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.config import (
    DATA_DIR,
    GEOJSON_PATH,
    MALAYSIA_LAT_MAX,
    MALAYSIA_LAT_MIN,
    MALAYSIA_LON_MAX,
    MALAYSIA_LON_MIN,
)
from backend.models import District

GEOCODE_CACHE_PATH = DATA_DIR / "geocode_cache.json"
NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
_USER_AGENT = "MalaysiaNewsHistoryMap/3.1 (research-geocoder; contact: local-admin)"

_GEO_LOCK = threading.Lock()
_LAST_NOMINATIM_CALL = 0.0
_CACHE_MEM: Optional[Dict[str, Any]] = None

# Known foreign datelines / cities & countries (used to avoid misplacing foreign wire news)
FOREIGN_DATELINES: Set[str] = {
    "SHENZHEN", "BEIJING", "SHANGHAI", "GUANGZHOU", "HONG KONG", "TAIPEI",
    "TOKYO", "OSAKA", "SEOUL", "SINGAPORE", "BANGKOK", "MANILA", "JAKARTA",
    "HANOI", "HO CHI MINH", "PHNOM PENH", "YANGON", "NEW DELHI", "MUMBAI",
    "KOLKATA", "BENGALURU", "DHAKA", "KARACHI", "ISLAMABAD", "KABUL",
    "RIYADH", "DUBAI", "DOHA", "ABU DHABI", "CAIRO", "JERUSALEM", "GAZA",
    "TEHRAN", "ANKARA", "ISTANBUL", "MOSCOW", "KYIV", "LONDON", "PARIS",
    "BERLIN", "MADRID", "ROME", "BRUSSELS", "GENEVA", "ZURICH", "VIENNA",
    "AMSTERDAM", "STOCKHOLM", "OSLO", "WARSAW", "ATHENS", "WASHINGTON",
    "NEW YORK", "LOS ANGELES", "CHICAGO", "SAN FRANCISCO", "HOUSTON",
    "TORONTO", "OTTAWA", "SYDNEY", "MELBOURNE", "CANBERRA", "AUCKLAND",
    "QUITO", "BOGOTA", "CARACAS", "LIMA", "BUENOS AIRES", "SAO PAULO",
}

FOREIGN_INDICATORS: Tuple[str, ...] = (
    "china", "chinese", "shenzhen", "guangdong", "shanghai", "beijing", "shenzhou",
    "xinhua", "spanish", "spain", "ecuador", "riyadh", "houthi", "ariane 6",
    "wall street", "us consumer", "us military", "us scrutiny", "united states",
    "pentagon", "white house", "greensteel australia", "australia", "thailand",
    "chula experts", "bangladesh", "bengal minister", "singapore global",
    "al nassr", "al-sadd", "cristiano ronaldo", "europe", "ukraine", "russia",
    "israel", "gaza", "iran", "japan", "south korea", "taiwan", "india",
    "pakistan", "philippines", "indonesia", "vietnam", "myanmar", "brunei",
    "britain", "uk ", "france", "germany", "italy", "canada", "mexico", "brazil",
)

MALAYSIA_CONTEXT_WORDS: Tuple[str, ...] = (
    "malaysia", "malaysian", "sabah", "sarawak", "selangor", "johor", "penang",
    "pulau pinang", "perak", "kedah", "kelantan", "terengganu", "pahang",
    "melaka", "malacca", "perlis", "negeri sembilan", "kuala lumpur",
    "putrajaya", "labuan", "klang", "keningau", "sandakan", "tawau", "kuching",
    "miri", "sibu", "ipoh", "seremban", "kuantan", "alor setar", "kota bharu",
    "kota kinabalu", "dewan rakyat", "dewan negara", "bursa", "ringgit",
    "kampung", "kg ", "sungai", "sg ", "jalan ", "taman ", "mukim ", "felda ",
    "daerah ", "pekan ", "bandar ", "sub-district", "native chief", "umno",
    "pakatan", "perikatan", "bernama", "padi fields", "bomba", "jpj", "pdrm",
    "sprm", "macc", "fadhlina", "anwar", "zahid", "hajiji", "abang johari",
)

# Words that look capitalized in sentences but are NOT Malaysian place names
STOP_PLACE_WORDS: Set[str] = {
    "the", "this", "that", "these", "those", "there", "their", "they", "them",
    "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten",
    "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday",
    "january", "february", "march", "april", "may", "june", "july", "august",
    "september", "october", "november", "december", "jan", "feb", "mar", "apr",
    "jun", "jul", "aug", "sep", "sept", "oct", "nov", "dec", "today", "yesterday",
    "tomorrow", "morning", "evening", "night", "week", "month", "year", "years",
    "police", "court", "ministry", "minister", "government", "federal", "state",
    "national", "department", "council", "board", "authority", "agency", "group",
    "company", "bank", "party", "association", "committee", "commission", "report",
    "according", "however", "meanwhile", "earlier", "later", "after", "before",
    "during", "about", "around", "under", "over", "into", "from", "with", "within",
    "among", "between", "through", "across", "against", "without", "malaysia",
    "malaysian", "local", "public", "residents", "villagers", "officials", "people",
    "photo", "xinhua", "bernama", "reuters", "afp", "apec", "asean", "unesco",
    "news", "daily", "express", "star", "mail", "post", "fmt", "today",
    "form", "primary", "secondary", "school", "students", "teachers", "women", "men",
    "global", "asia", "pacific", "world", "international", "regional", "europe",
    "china", "singapore", "thailand", "indonesia", "australia", "japan", "india",
    "america", "united", "states", "south", "north", "east", "west", "central",
    "chinese", "spanish", "american", "british", "japanese", "korean", "thai",
    "ringgit", "million", "billion", "percent", "rm", "usd", "us", "uk", "eu",
    "new", "old", "big", "small", "first", "second", "third", "last", "next",
}


# ---------------------------------------------------------------------------
# 1. Pure-Python DOSM Point-in-Polygon Index (160 official Malaysia districts)
# ---------------------------------------------------------------------------
def _point_in_ring(lon: float, lat: float, ring: List[List[float]]) -> bool:
    inside = False
    n = len(ring)
    if n < 3:
        return False
    j = n - 1
    for i in range(n):
        xi, yi = ring[i][0], ring[i][1]
        xj, yj = ring[j][0], ring[j][1]
        if ((yi > lat) != (yj > lat)) and (
            lon < (xj - xi) * (lat - yi) / ((yj - yi) + 1e-15) + xi
        ):
            inside = not inside
        j = i
    return inside


class DistrictPolygonIndex:
    """Fast Point-in-Polygon lookup mapping any Malaysian (lat, lon) to its official DOSM district."""

    _instance: Optional["DistrictPolygonIndex"] = None

    def __init__(self):
        self.polygons: List[Tuple[str, float, float, float, float, List[List[List[float]]]]] = []
        if not GEOJSON_PATH.exists():
            return
        data = json.loads(GEOJSON_PATH.read_text(encoding="utf-8"))
        for feat in data.get("features", []):
            props = feat.get("properties", {})
            ref = str(props.get("code_state_district") or f"{props.get('state')}_{props.get('district')}")
            geom = feat.get("geometry") or {}
            gtype = geom.get("type")
            coords = geom.get("coordinates") or []
            polys = [coords] if gtype == "Polygon" else (coords if gtype == "MultiPolygon" else [])
            for poly in polys:
                if not poly or not poly[0]:
                    continue
                outer = poly[0]
                lons = [p[0] for p in outer]
                lats = [p[1] for p in outer]
                self.polygons.append((ref, min(lons), min(lats), max(lons), max(lats), poly))

    @classmethod
    def get(cls) -> "DistrictPolygonIndex":
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    def find_boundary_ref(self, lat: float, lon: float) -> Optional[str]:
        for ref, min_x, min_y, max_x, max_y, poly in self.polygons:
            if not (min_x <= lon <= max_x and min_y <= lat <= max_y):
                continue
            if _point_in_ring(lon, lat, poly[0]):
                # Exclude holes if any
                in_hole = any(_point_in_ring(lon, lat, hole) for hole in poly[1:])
                if not in_hole:
                    return ref
        return None


def resolve_district_by_coords(session: Session, lat: float, lon: float) -> Optional[District]:
    """Map exact (lat, lon) inside Malaysia to the official DOSM District row."""
    if not (MALAYSIA_LAT_MIN <= lat <= MALAYSIA_LAT_MAX and MALAYSIA_LON_MIN <= lon <= MALAYSIA_LON_MAX):
        return None

    ref = DistrictPolygonIndex.get().find_boundary_ref(lat, lon)
    if ref:
        dist = session.execute(
            select(District).where(District.boundary_ref == ref)
        ).scalar_one_or_none()
        if dist:
            return dist

    # Coastal / island fallback: nearest district centroid within ~0.35 deg (~38 km)
    districts = session.execute(select(District)).scalars().all()
    best: Optional[District] = None
    best_d2 = 0.35 * 0.35
    for d in districts:
        d2 = (d.latitude - lat) ** 2 + (d.longitude - lon) ** 2
        if d2 < best_d2:
            best_d2 = d2
            best = d
    return best


# ---------------------------------------------------------------------------
# 2. Foreign vs Malaysian Article Check & Dynamic Place Extraction
# ---------------------------------------------------------------------------
DATELINE_RE = re.compile(
    r"^\s*(?:[A-Za-z0-9 .,'-]+?\s+photo\s+)?([A-Z][A-Z\s\-]{2,28})(?:\s*\([^)]{2,20}\))?\s*[:\-–—]",
)

# Malaysian named toponym patterns: Kampung/Kg, Sungai/Sg, Jalan/Jln, Taman, Bandar, Pekan, Mukim, Felda, Pulau, Bukit, Kuala
MY_TOPONYM_RE = re.compile(
    r"\b("
    r"(?:Kampung|Kg\.?|Sungai|Sg\.?|Jalan|Jln\.?|Taman|Tmn\.?|Bandar|Pekan|Mukim|Felda|Pulau|Bukit|Bkt\.?|Kuala|Pasar|Hospital|Universiti|SMK|SK|Lembah|Tanjung|Tg\.?|Teluk|Pantai|Batu)\s+"
    r"[A-Z][a-zA-Z'\-]+(?:\s+[A-Z][a-zA-Z'\-]+){0,2}"
    r")\b"
)

# Sub-district / village / town suffix patterns (e.g. "Dalit Sub-district", "Sook village")
SUFFIX_PLACE_RE = re.compile(
    r"\b([A-Z][a-zA-Z'\-]+(?:\s+[A-Z][a-zA-Z'\-]+)?)\s+(?:Sub-district|sub-district|village|Village|town|Town|township|district|District|mukim|island|Island)\b"
)

# Preposition context phrases: "in Bingkor", "at Sook", "near Merampong"
PREP_PLACE_RE = re.compile(
    r"\b(?:in|at|near|around|outside|across|from)\s+([A-Z][a-zA-Z'\-]+(?:\s+[A-Z][a-zA-Z'\-]+){0,2})\b"
)


def detect_foreign_dateline(text: str) -> Optional[str]:
    m = DATELINE_RE.search((text or "").strip())
    if not m:
        return None
    dl = re.sub(r"\s+", " ", m.group(1).strip()).upper()
    if dl in FOREIGN_DATELINES:
        return dl.title()
    return None


def is_foreign_non_malaysia_article(title: str, summary: str, body: str = "") -> Tuple[bool, Optional[str]]:
    """Return (True, reason) if article is clearly foreign wire news with no Malaysia context."""
    combined = f"{title} {summary} {body}".lower()
    has_my = any(w in combined for w in MALAYSIA_CONTEXT_WORDS)

    dl = detect_foreign_dateline(summary) or detect_foreign_dateline(body)
    if dl and not has_my:
        return True, f"Foreign dateline ({dl})"

    # Check strong foreign signals when zero Malaysian context words appear
    if not has_my:
        for fw in FOREIGN_INDICATORS:
            if fw in combined:
                return True, f"International news ({fw.strip().title()})"

    return False, None


def _clean_candidate(raw: str) -> Optional[str]:
    cand = re.sub(r"\s+", " ", raw.strip(" ,.;:()\"'"))
    if len(cand) < 3 or len(cand) > 55:
        return None
    words = cand.split()
    # Trim trailing stop words
    while words and words[-1].lower() in STOP_PLACE_WORDS:
        words.pop()
    while words and words[0].lower() in STOP_PLACE_WORDS:
        words.pop(0)
    if not words:
        return None
    cand = " ".join(words)
    if len(cand) < 3 or cand.lower() in STOP_PLACE_WORDS:
        return None
    if cand.upper() in FOREIGN_DATELINES:
        return None
    return cand


def extract_place_candidates(title: str, summary: str, body: str = "") -> List[str]:
    """
    Extract ordered Malaysian place candidates from news text:
      1. Newspaper dateline (e.g. 'BINGKOR:', 'SOOK:')
      2. Explicit Malaysian toponyms ('Kampung Merampong', 'Kg Kahaba', 'Sungai Pagalan', 'Jalan ...')
      3. Sub-district / village / town phrases ('Sook village', 'Dalit Sub-district')
      4. Preposition phrases in headline & summary ('in Bingkor', 'at ...')
    """
    candidates: List[str] = []
    seen: Set[str] = set()

    def add(raw: str):
        c = _clean_candidate(raw)
        if not c:
            return
        # Expand Kg / Sg abbreviations for better Nominatim hit rate
        norm = re.sub(r"^Kg\.?\s+", "Kampung ", c, flags=re.IGNORECASE)
        norm = re.sub(r"^Sg\.?\s+", "Sungai ", norm, flags=re.IGNORECASE)
        norm = re.sub(r"^Jln\.?\s+", "Jalan ", norm, flags=re.IGNORECASE)
        norm = re.sub(r"^Tmn\.?\s+", "Taman ", norm, flags=re.IGNORECASE)
        key = norm.lower()
        if key not in seen:
            seen.add(key)
            candidates.append(norm)

    # 1. Dateline at start of summary or body (highest signal in Malaysian journalism!)
    for txt in (summary, body):
        m = DATELINE_RE.search((txt or "").strip())
        if m:
            raw_dl = re.sub(r"\s+", " ", m.group(1).strip())
            if raw_dl.upper() not in FOREIGN_DATELINES and raw_dl.lower() not in STOP_PLACE_WORDS:
                add(raw_dl.title())

    # 2. Preposition places in title (e.g., "Erosion threatens padi fields in Bingkor")
    for m in PREP_PLACE_RE.finditer(title or ""):
        add(m.group(1))

    # 3. Village / Sub-district phrases across title + summary + body
    combined = f"{title or ''}\n{summary or ''}\n{body or ''}"
    for m in SUFFIX_PLACE_RE.finditer(combined):
        add(m.group(1))

    # 4. Explicit Malaysian toponyms (Kampung, Sungai, Jalan, Taman, Bandar, etc.)
    for m in MY_TOPONYM_RE.finditer(combined):
        add(m.group(1))

    # 5. Preposition places in summary & body
    for m in PREP_PLACE_RE.finditer(f"{summary or ''}\n{body or ''}"):
        add(m.group(1))

    return candidates[:8]


# ---------------------------------------------------------------------------
# 3. Real Article Text Reader (reads the actual webpage when RSS blurb lacks location)
# ---------------------------------------------------------------------------
def fetch_article_lead_text(article_url: str, timeout: int = 4) -> str:
    """Fetch and extract the lead text of a real news article URL."""
    if not article_url or not article_url.startswith(("http://", "https://")):
        return ""
    try:
        resp = requests.get(
            article_url,
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
            },
            timeout=timeout,
        )
        if resp.status_code != 200:
            return ""
        soup = BeautifulSoup(resp.text, "html.parser")
        for tag in soup(["script", "style", "nav", "footer", "header", "aside"]):
            tag.decompose()
        container = soup.find("article") or soup.find("main") or soup.body
        if not container:
            return ""
        paras = [
            re.sub(r"\s+", " ", p.get_text(" ", strip=True))
            for p in container.find_all("p")
        ]
        good = [p for p in paras if len(p) >= 30][:8]
        return "\n".join(good)[:2200]
    except Exception:
        return ""


_BAD_IMG_PATTERNS = (
    "favicon", "logo", "avatar", "icon", "sprite", "pixel", "1x1",
    "doubleclick", "gravatar", "badge", "spacer", "blank.gif", "data:image",
)


def _is_usable_news_image(url: str) -> bool:
    if not url or not isinstance(url, str):
        return False
    u = url.strip()
    if not u.startswith(("http://", "https://")) or len(u) > 950:
        return False
    low = u.lower()
    if any(b in low for b in _BAD_IMG_PATTERNS):
        return False
    return True


def fetch_article_image(article_url: str, timeout: int = 5) -> Optional[str]:
    """Fetch the primary news photo (og:image / twitter:image / article img) from a real news URL."""
    if not article_url or not article_url.startswith(("http://", "https://")):
        return None
    try:
        resp = requests.get(
            article_url,
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
            },
            timeout=timeout,
        )
        if resp.status_code != 200 or "html" not in (resp.headers.get("Content-Type") or "").lower():
            return None
        soup = BeautifulSoup(resp.text[:160000], "html.parser")

        # 1. Open Graph / Twitter Card image (highest quality official article photo)
        for attrs in (
            {"property": "og:image:secure_url"},
            {"property": "og:image"},
            {"name": "twitter:image"},
            {"property": "twitter:image"},
            {"name": "twitter:image:src"},
        ):
            meta = soup.find("meta", attrs=attrs)
            if meta and meta.get("content"):
                cand = urljoin(article_url, meta["content"].strip())
                if _is_usable_news_image(cand):
                    return cand

        # 2. Fallback: first real photo inside <article> or <main>
        container = soup.find("article") or soup.find("main")
        if container:
            for img in container.find_all("img", limit=8):
                src = img.get("src") or img.get("data-src") or img.get("data-lazy-src") or ""
                cand = urljoin(article_url, src.strip())
                if _is_usable_news_image(cand):
                    return cand
        return None
    except Exception:
        return None


# ---------------------------------------------------------------------------
# 4. Cached OpenStreetMap Nominatim Malaysia Geocoder
# ---------------------------------------------------------------------------
def _load_cache() -> Dict[str, Any]:
    global _CACHE_MEM
    if _CACHE_MEM is not None:
        return _CACHE_MEM
    if GEOCODE_CACHE_PATH.exists():
        try:
            _CACHE_MEM = json.loads(GEOCODE_CACHE_PATH.read_text(encoding="utf-8"))
            return _CACHE_MEM
        except Exception:
            pass
    _CACHE_MEM = {}
    return _CACHE_MEM


def _save_cache(cache: Dict[str, Any]) -> None:
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        GEOCODE_CACHE_PATH.write_text(
            json.dumps(cache, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except Exception:
        pass


def geocode_malaysia_place(
    place_query: str,
    *,
    state_hint: Optional[str] = None,
    allow_network: bool = True,
) -> Optional[Dict[str, Any]]:
    """
    Geocode a place name strictly within Malaysia (countrycodes=my).
    Results (and misses) are cached permanently in data/geocode_cache.json.
    """
    global _LAST_NOMINATIM_CALL
    key = f"{place_query.strip().lower()}|{(state_hint or '').strip().lower()}"

    with _GEO_LOCK:
        cache = _load_cache()
        if key in cache:
            return cache[key]  # dict or None (cached miss)

        if not allow_network:
            return None

        # Polite Nominatim rate limit (~1.05s between network requests)
        elapsed = time.monotonic() - _LAST_NOMINATIM_CALL
        if elapsed < 1.05:
            time.sleep(1.05 - elapsed)

        q = f"{place_query}, {state_hint}, Malaysia" if state_hint else f"{place_query}, Malaysia"
        params = {
            "q": q,
            "countrycodes": "my",
            "format": "json",
            "limit": 3,
            "addressdetails": 1,
        }
        result = None
        try:
            _LAST_NOMINATIM_CALL = time.monotonic()
            resp = requests.get(
                NOMINATIM_URL,
                params=params,
                headers={"User-Agent": _USER_AGENT},
                timeout=6,
            )
            if resp.status_code == 200:
                hits = resp.json() or []
                for hit in hits:
                    lat = float(hit["lat"])
                    lon = float(hit["lon"])
                    if not (
                        MALAYSIA_LAT_MIN <= lat <= MALAYSIA_LAT_MAX
                        and MALAYSIA_LON_MIN <= lon <= MALAYSIA_LON_MAX
                    ):
                        continue
                    # Only accept genuine geographic features (not a cafe/shop named "Hollywood" or "Rome"!)
                    osm_class = (hit.get("class") or "").lower()
                    osm_type = (hit.get("type") or "").lower()
                    if osm_class not in (
                        "place", "boundary", "waterway", "highway", "natural",
                        "landuse", "railway", "aeroway", "leisure", "tourism",
                    ):
                        continue
                    if osm_type in ("country", "state"):
                        continue

                    # Sanity check: returned primary name must closely match the candidate query
                    disp = (hit.get("display_name") or "").lower()
                    first_seg = disp.split(",")[0].strip()
                    q_tokens = [
                        t for t in re.findall(r"[a-z]+", place_query.lower())
                        if len(t) >= 3 and t not in ("kampung", "sungai", "jalan", "taman")
                    ]
                    if q_tokens and not all(t in first_seg for t in q_tokens):
                        continue
                    addr = hit.get("address") or {}
                    accuracy = "exact" if osm_type in ("village", "hamlet", "suburb", "neighbourhood", "road", "river", "park", "island", "station", "marketplace") else "place"
                    result = {
                        "place_name": place_query,
                        "display_name": hit.get("display_name") or place_query,
                        "latitude": round(lat, 5),
                        "longitude": round(lon, 5),
                        "state_hint": addr.get("state") or "",
                        "location_accuracy": accuracy,
                    }
                    break
        except Exception:
            # Don't permanently cache transient network errors (e.g. offline sandbox)
            return None

        cache[key] = result
        _save_cache(cache)
        return result


def infer_state_hint_from_source(source_name: str, text: str) -> Optional[str]:
    """Use regional newspaper identity as a helpful geocoding hint (never forces wrong state)."""
    low_src = (source_name or "").lower()
    low_txt = (text or "").lower()
    if "daily express" in low_src or "sabah" in low_txt:
        return "Sabah"
    if "borneo post" in low_src and "sarawak" in low_txt:
        return "Sarawak"
    return None
