"""Backfill real 2021-2025 Malaysian news history from GDELT Doc 2.0 historical windows
with strict Malaysia-only relevance filtering, automatic district matching, and news photos."""
from datetime import date, datetime
from pathlib import Path
import sys
import time
from typing import List, Tuple

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import requests
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from backend.config import get_rolling_5yr_window
from backend.db import get_session, init_db
from backend.importer import _normalize_title, _normalize_url, _parse_rss_date
from backend.location_matcher import LocationMatcher, classify_categories, clean_summary
from backend.models import Category, ImportLog, News, NewsTag, utcnow
from backend.validation import is_valid_url

GDELT_URL = "https://api.gdeltproject.org/api/v2/doc/doc"
USER_AGENT = "MalaysiaNewsHistoryMap/4.0 (+https://github.com/Kimyoo36/malaysia-news-history-map)"

# Historical windows spanning 2022-2025 (polite, spaced queries)
DEFAULT_WINDOWS: List[Tuple[str, str, str]] = [
    ("2022-H1", "20220115000000", "20220630235959"),
    ("2022-H2", "20220701000000", "20221231235959"),
    ("2023-H1", "20230101000000", "20230630235959"),
    ("2023-H2", "20230701000000", "20231231235959"),
    ("2024-H1", "20240101000000", "20240630235959"),
    ("2024-H2", "20240701000000", "20241231235959"),
    ("2025-H1", "20250101000000", "20250630235959"),
    ("2025-H2", "20250701000000", "20251231235959"),
]

MY_QUERY = (
    '(Malaysia OR Sabah OR Sarawak OR Selangor OR Johor OR Penang OR Perak OR '
    'Kedah OR Kelantan OR Terengganu OR Pahang OR Melaka OR "Kuala Lumpur" OR Putrajaya) '
    'sourcecountry:MY sourcelang:english'
)


def backfill_history(max_per_window: int = 40, pause_sec: float = 2.0) -> int:
    init_db()
    min_date, max_date = get_rolling_5yr_window()
    total_added = 0

    with get_session() as session:
        matcher = LocationMatcher(session)
        cat_by_name = {
            c.name.lower(): c.id for c in session.execute(select(Category)).scalars().all()
        }
        existing_urls = {
            _normalize_url(u) for u in session.execute(select(News.article_url)).scalars().all()
        }
        existing_titles = {
            _normalize_title(t)
            for t in session.execute(select(News.title).where(News.is_sample.is_(False))).scalars().all()
        }

    for label, start_dt, end_dt in DEFAULT_WINDOWS:
        started = utcnow()
        fetched = 0
        added = 0
        skipped = 0
        err_msg = None
        try:
            params = {
                "query": MY_QUERY,
                "mode": "artlist",
                "maxrecords": str(max_per_window),
                "startdatetime": start_dt,
                "enddatetime": end_dt,
                "format": "json",
                "sort": "datedesc",
            }
            resp = requests.get(GDELT_URL, params=params, headers={"User-Agent": USER_AGENT}, timeout=18)
            resp.raise_for_status()
            articles = (resp.json() or {}).get("articles") or []
            fetched = len(articles)

            with get_session() as session:
                for art in articles:
                    url = _normalize_url((art.get("url") or "").strip())
                    title = (art.get("title") or "").strip()
                    nt = _normalize_title(title)
                    if (
                        not title
                        or not is_valid_url(url)
                        or url in existing_urls
                        or (len(nt) >= 20 and nt in existing_titles)
                    ):
                        skipped += 1
                        continue

                    pub_dt = _parse_rss_date(art.get("seendate") or "")
                    if not isinstance(pub_dt, date) or pub_dt < min_date or pub_dt > max_date:
                        skipped += 1
                        continue

                    domain = (art.get("domain") or "GDELT Malaysia").strip()[:120]
                    social_img = (art.get("socialimage") or "").strip()
                    img_url = social_img if is_valid_url(social_img) else None
                    summary = clean_summary(title, title, domain)

                    # Fast local/strict Malaysia-only match (avoid slow web fetches for historical archives)
                    res = matcher.smart_match(
                        title,
                        summary,
                        article_url=url,
                        source_name=domain,
                        allow_web_read=False,
                        allow_geocode=False,
                    )
                    if res["is_foreign"] or not res.get("is_malaysia", True) or not res["location"]:
                        skipped += 1
                        continue

                    loc = res["location"]
                    pname, sec_names, conf = classify_categories(title, summary, source_hint=domain)
                    primary_cat_id = cat_by_name.get(pname.lower()) or cat_by_name.get("other")
                    sec_cat_ids = [
                        cat_by_name[sn.lower()]
                        for sn in sec_names
                        if sn.lower() in cat_by_name and cat_by_name[sn.lower()] != primary_cat_id
                    ][:2]

                    now_ts = utcnow()
                    news = News(
                        title=title[:300],
                        summary=summary,
                        published_date=pub_dt,
                        primary_category_id=primary_cat_id,
                        district_id=loc["district_id"],
                        place_name=loc["place_name"],
                        latitude=loc["latitude"],
                        longitude=loc["longitude"],
                        location_accuracy=loc["location_accuracy"],
                        source_name=domain,
                        article_url=url,
                        image_url=img_url,
                        view_count=0,
                        is_sample=False,
                        classification_confidence=conf,
                        status="published",
                        created_at=now_ts,
                        updated_at=now_ts,
                    )
                    news.tag_links = [NewsTag(category_id=cid) for cid in sec_cat_ids]
                    try:
                        with session.begin_nested():
                            session.add(news)
                            session.flush()
                        existing_urls.add(url)
                        if len(nt) >= 20:
                            existing_titles.add(nt)
                        added += 1
                        total_added += 1
                    except IntegrityError:
                        skipped += 1
        except Exception as exc:
            err_msg = str(exc)[:300]

        with get_session() as session:
            session.add(ImportLog(
                started_at=started,
                finished_at=utcnow(),
                source=f"GDELT Historical Backfill ({label})",
                fetched_count=fetched,
                added_count=added,
                skipped_count=skipped,
                needs_location_count=0,
                error_message=err_msg,
            ))

        print(f"  [{label}] fetched={fetched}, +{added} published, {skipped} skipped" + (f" (err: {err_msg})" if err_msg else ""))
        time.sleep(pause_sec)

    print(f"Historical 2022-2025 backfill complete: +{total_added} real Malaysian articles added.")
    return total_added


if __name__ == "__main__":
    backfill_history()
