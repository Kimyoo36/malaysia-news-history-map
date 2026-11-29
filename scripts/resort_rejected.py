"""Re-sort all currently rejected/unlocated articles using the upgraded District vs State-wide
matcher + strict Malaysia-only, No-Politics, No-Crime filters:
  - Deletes leaked global/politics/crime real articles from rejected.
  - Publishes District-matched articles to their District (district + state).
  - Publishes State-wide articles (district != state!) directly to their State (Negeri) only.
  - Keeps only truly nationwide/unlocated eligible Malaysian articles in Admin rejected table.
"""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from backend.db import get_session, init_db, rebuild_fts_index
from backend.location_matcher import LocationMatcher, classify_categories
from backend.models import Category, News, NewsTag, utcnow


def resort_rejected() -> None:
    init_db()
    pub_district = []
    pub_state = []
    deleted_excl = []
    kept_rej = []

    with get_session() as session:
        matcher = LocationMatcher(session)
        cat_by_name = {
            c.name.lower(): c.id for c in session.execute(select(Category)).scalars().all()
        }
        rows = session.execute(
            select(News)
            .options(selectinload(News.tag_links))
            .where(News.status.in_(("rejected", "needs_location")))
            .order_by(News.published_date.desc(), News.id.desc())
        ).scalars().all()

        for item in rows:
            if item.is_sample:
                kept_rej.append((item.id, "SAMPLE", item.title))
                continue

            res = matcher.smart_match(
                item.title,
                item.summary,
                article_url=None,  # Fast local + State-wide + strict exclusion re-sort
                source_name=item.source_name,
                allow_web_read=False,
                allow_geocode=False,
            )

            if res["is_foreign"] or not res.get("is_malaysia", True):
                deleted_excl.append((item.id, res.get("foreign_reason") or "Excluded", item.title))
                session.delete(item)
                continue

            loc = res["location"]
            if loc:
                item.district_id = loc["district_id"]
                item.state_name = loc["state"]
                item.place_name = loc["place_name"]
                item.latitude = loc["latitude"]
                item.longitude = loc["longitude"]
                item.location_accuracy = loc["location_accuracy"]
                item.status = "published"
                item.updated_at = utcnow()

                # Reclassify cleanly with whole-word 13-category classifier
                pname, sec_names, conf = classify_categories(item.title, item.summary, item.source_name or "")
                new_cid = cat_by_name.get(pname.lower())
                if new_cid:
                    item.primary_category_id = new_cid
                    item.classification_confidence = conf
                    item.tag_links.clear()
                    session.flush()
                    seen = {new_cid}
                    for sn in sec_names[:2]:
                        scid = cat_by_name.get(sn.lower())
                        if scid and scid not in seen:
                            item.tag_links.append(NewsTag(news_id=item.id, category_id=scid))
                            seen.add(scid)

                if loc["district_id"] is None:
                    pub_state.append((item.id, loc["state"], item.title))
                else:
                    pub_district.append((item.id, f"{loc['district_name']}, {loc['state']}", item.title))
            else:
                kept_rej.append((item.id, "REAL", item.title))

        session.flush()

    rebuild_fts_index()

    print(f"=== REJECTED QUEUE RE-SORT COMPLETE ===")
    print(f"Published to specific DISTRICT (district + state): {len(pub_district)}")
    for rid, loc_lbl, t in pub_district:
        print(f"  [DIST #{rid}] {loc_lbl:28s} | {t[:75]}")

    print(f"\nPublished as STATE-WIDE (state only, district != state): {len(pub_state)}")
    for rid, st_lbl, t in pub_state:
        print(f"  [STATE #{rid}] {st_lbl:20s} | {t[:75]}")

    print(f"\nDeleted excluded (Global / Politics / Crime): {len(deleted_excl)}")
    for rid, rsn, t in deleted_excl:
        print(f"  [DEL #{rid}] {rsn:34s} | {t[:65]}")

    print(f"\nRemaining in Rejected (truly nationwide / no district or state): {len(kept_rej)}")
    for rid, kind, t in kept_rej:
        print(f"  [KEEP #{rid} {kind}] {t[:85]}")


if __name__ == "__main__":
    resort_rejected()
