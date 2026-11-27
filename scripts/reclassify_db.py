"""Re-classify existing real articles using the upgraded bilingual (EN + BM) 14-category
classifier (including Tourism & Heritage) to dramatically shrink low-confidence items."""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from backend.config import LOW_CONFIDENCE_THRESHOLD
from backend.db import get_session, init_db
from backend.location_matcher import classify_categories
from backend.models import Category, News, NewsTag, utcnow


def reclassify_real_articles() -> None:
    init_db()
    updated = 0
    before_low = 0
    after_low = 0
    tourism_hits = 0

    with get_session() as session:
        cat_by_name = {
            c.name.lower(): c.id for c in session.execute(select(Category)).scalars().all()
        }
        rows = session.execute(
            select(News)
            .options(selectinload(News.tag_links))
            .where(News.is_sample.is_(False))
        ).scalars().all()

        for item in rows:
            if (item.classification_confidence or 1.0) < LOW_CONFIDENCE_THRESHOLD:
                before_low += 1
            pname, sec_names, conf = classify_categories(item.title, item.summary, item.source_name or "")
            new_cid = cat_by_name.get(pname.lower())
            if not new_cid:
                continue

            if conf < LOW_CONFIDENCE_THRESHOLD:
                after_low += 1
            if pname == "Tourism & Heritage":
                tourism_hits += 1

            # Update if confidence improved or category moved out of Other / into Tourism & Heritage
            if (
                conf > (item.classification_confidence or 0.0)
                or new_cid != item.primary_category_id
            ):
                item.primary_category_id = new_cid
                item.classification_confidence = conf
                item.updated_at = utcnow()
                item.tag_links.clear()
                session.flush()
                seen = {new_cid}
                for sn in sec_names[:2]:
                    scid = cat_by_name.get(sn.lower())
                    if scid and scid not in seen:
                        item.tag_links.append(NewsTag(news_id=item.id, category_id=scid))
                        seen.add(scid)
                updated += 1
        session.flush()

    print(
        f"Reclassified {updated} real articles: low-confidence dropped from {before_low} -> {after_low}; "
        f"Tourism & Heritage real articles: {tourism_hits}."
    )


if __name__ == "__main__":
    reclassify_real_articles()
