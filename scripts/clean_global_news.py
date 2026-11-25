"""Audit and purge all global/foreign/non-Malaysian news, duplicate headlines,
and foreign geocode cache keys from data/malaysia_news.db."""
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sqlalchemy import select

from backend.config import DATA_DIR
from backend.db import get_session, init_db, rebuild_fts_index
from backend.importer import _normalize_title
from backend.location_matcher import LocationMatcher, check_malaysia_relevance, _NON_PLACE_WORDS
from backend.models import News


def clean_geocode_cache() -> int:
    cache_path = DATA_DIR / "geocode_cache.json"
    if not cache_path.exists():
        return 0
    try:
        data = json.loads(cache_path.read_text(encoding="utf-8"))
    except Exception:
        return 0
    removed = 0
    cleaned = {}
    for k, v in data.items():
        base = k.split("|", 1)[0].strip().lower()
        if base in _NON_PLACE_WORDS or len(base) < 4:
            removed += 1
            continue
        cleaned[k] = v
    if removed:
        cache_path.write_text(json.dumps(cleaned, indent=2), encoding="utf-8")
    return removed


def clean_database(dry_run: bool = False) -> None:
    init_db()
    removed_pub = []
    removed_rej = []
    removed_dupes = []
    kept_rej = []

    with get_session() as session:
        matcher = LocationMatcher(session)
        rows = session.execute(
            select(News).where(News.is_sample.is_(False)).order_by(News.id.asc())
        ).scalars().all()

        seen_titles = {}
        for item in rows:
            is_my, reason = check_malaysia_relevance(
                item.title,
                item.summary,
                source_name=item.source_name,
                has_known_place_fn=matcher._has_known_malaysia_place,
            )
            if not is_my:
                entry = (item.id, item.status, item.title, reason)
                if item.status == "published":
                    removed_pub.append(entry)
                else:
                    removed_rej.append(entry)
                if not dry_run:
                    session.delete(item)
                continue

            # Deduplicate identical headlines (keep the first one, or swap if the newer one has an image/published status)
            nt = _normalize_title(item.title)
            if len(nt) >= 20:
                if nt in seen_titles:
                    prev = seen_titles[nt]
                    # Prefer published with image
                    prev_score = (1 if prev.status == "published" else 0, 1 if prev.image_url else 0)
                    cur_score = (1 if item.status == "published" else 0, 1 if item.image_url else 0)
                    if cur_score > prev_score:
                        removed_dupes.append((prev.id, prev.status, prev.title))
                        if not dry_run:
                            session.delete(prev)
                        seen_titles[nt] = item
                    else:
                        removed_dupes.append((item.id, item.status, item.title))
                        if not dry_run:
                            session.delete(item)
                        continue
                else:
                    seen_titles[nt] = item

            if item.status != "published":
                kept_rej.append((item.id, item.published_date.isoformat(), item.title))

        if not dry_run:
            session.flush()

    if not dry_run:
        rebuild_fts_index()
        cache_removed = clean_geocode_cache()
    else:
        cache_removed = 0

    print(f"=== CLEANUP {'(DRY RUN)' if dry_run else 'APPLIED'} ===")
    print(f"Global/non-MY removed from PUBLISHED: {len(removed_pub)}")
    for rid, st, t, rsn in removed_pub:
        print(f"  [DEL PUB #{rid}] {t[:85]}  --> {rsn}")

    print(f"\nGlobal/non-MY removed from REJECTED/NEEDS_LOC: {len(removed_rej)}")
    for rid, st, t, rsn in removed_rej:
        print(f"  [DEL REJ #{rid}] {t[:85]}  --> {rsn}")

    print(f"\nDuplicate real headlines removed: {len(removed_dupes)}")
    for rid, st, t in removed_dupes:
        print(f"  [DEL DUP #{rid} ({st})] {t[:85]}")

    print(f"\nRemaining Malaysia-only REJECTED (unlocated) real items: {len(kept_rej)}")
    for rid, dt, t in kept_rej:
        print(f"  [KEEP REJ #{rid} {dt}] {t[:90]}")

    print(f"\nForeign geocode_cache keys removed: {cache_removed}")


if __name__ == "__main__":
    dry = "--dry-run" in sys.argv
    clean_database(dry_run=dry)
