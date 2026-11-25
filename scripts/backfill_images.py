"""Backfill real news photos (og:image / twitter:image / RSS media) for all real articles
in the database using a polite concurrent thread pool."""
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
import sys
from typing import Dict, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sqlalchemy import select

from backend.config import LIVE_IMPORT_SOURCES
from backend.db import get_session, init_db
from backend.geo_reader import fetch_article_image
from backend.importer import fetch_rss_items
from backend.models import News


def _fetch_one(row_info: Tuple[int, str]) -> Tuple[int, Optional[str]]:
    nid, url = row_info
    img = fetch_article_image(url, timeout=5)
    return nid, img


def backfill_real_news_images(max_workers: int = 12) -> None:
    init_db()

    # Step 1: Quickly pull image URLs straight from live RSS feeds (fast & avoids extra HTTP hits)
    rss_image_map: Dict[str, str] = {}
    for src in LIVE_IMPORT_SOURCES:
        if src["type"] != "rss":
            continue
        try:
            for item in fetch_rss_items(src["url"], src.get("source_name", src["name"]), timeout=8):
                if item.get("url") and item.get("image_url"):
                    rss_image_map[item["url"].strip()] = item["image_url"].strip()
        except Exception:
            pass

    with get_session() as session:
        rows = session.execute(
            select(News).where(
                News.is_sample.is_(False),
                News.image_url.is_(None),
            )
        ).scalars().all()

        from_rss = 0
        to_fetch = []
        for r in rows:
            if r.article_url in rss_image_map:
                r.image_url = rss_image_map[r.article_url]
                from_rss += 1
            else:
                to_fetch.append((r.id, r.article_url))
        session.flush()

    print(f"Step 1 (RSS feeds): matched {from_rss} images; fetching og:image for {len(to_fetch)} remaining real articles...")

    # Step 2: Concurrently fetch og:image / twitter:image from each real article webpage
    found_map: Dict[int, str] = {}
    if to_fetch:
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            futs = [pool.submit(_fetch_one, pair) for pair in to_fetch]
            for fut in as_completed(futs):
                nid, img = fut.result()
                if img:
                    found_map[nid] = img

    if found_map:
        with get_session() as session:
            for nid, img in found_map.items():
                obj = session.get(News, nid)
                if obj:
                    obj.image_url = img
            session.flush()

    print(
        f"Image backfill complete: +{from_rss} from RSS, +{len(found_map)} from article og:image "
        f"(total updated: {from_rss + len(found_map)} / {from_rss + len(to_fetch)})."
    )


if __name__ == "__main__":
    backfill_real_news_images()
