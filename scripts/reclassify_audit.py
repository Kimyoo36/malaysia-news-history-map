"""Re-audit and re-classify all published Malaysian news articles using the upgraded
headline-prioritized, landmark-guarded classifier and strict crime/politics filters."""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sqlalchemy import delete, select
from sqlalchemy.orm import joinedload

from backend.db import get_session, init_db, rebuild_fts_index
from backend.location_matcher import classify_categories, is_crime_news, is_political_news
from backend.models import Category, News, NewsTag, View


def reclassify_all() -> None:
    init_db()
    removed_ids = []
    changed = []

    with get_session() as session:
        cats = session.execute(select(Category)).scalars().all()
        cat_by_name = {c.name: c for c in cats}
        cat_by_id = {c.id: c for c in cats}
        other_cat = cat_by_name["Other"]

        rows = session.execute(
            select(News)
            .options(joinedload(News.tag_links))
            .where(News.is_sample.is_(False))
        ).scalars().unique().all()

        for item in rows:
            is_cr, cr_rsn = is_crime_news(item.title, item.summary)
            is_pol, pol_rsn = is_political_news(item.title, item.summary)
            if is_cr or is_pol:
                removed_ids.append((item.id, item.title, cr_rsn or pol_rsn))
                continue

            if item.status != "published":
                continue

            old_name = cat_by_id[item.primary_category_id].name if item.primary_category_id in cat_by_id else "?"
            new_primary_name, new_sec_names, new_conf = classify_categories(
                item.title,
                item.summary,
                source_hint=f"{item.source_name or ''} {item.article_url or ''}",
            )
            new_cat = cat_by_name.get(new_primary_name) or other_cat
            new_tag_ids = [
                cat_by_name[sn].id
                for sn in new_sec_names[:2]
                if sn in cat_by_name and cat_by_name[sn].id != new_cat.id
            ]

            if new_cat.id != item.primary_category_id:
                changed.append((item.id, old_name, new_cat.name, item.title))
                item.primary_category_id = new_cat.id
                item.classification_confidence = new_conf
                item.tag_links = [NewsTag(category_id=cid) for cid in new_tag_ids]
            else:
                item.classification_confidence = new_conf

        if removed_ids:
            rem_id_list = [r[0] for r in removed_ids]
            session.execute(delete(NewsTag).where(NewsTag.news_id.in_(rem_id_list)))
            session.execute(delete(View).where(View.news_id.in_(rem_id_list)))
            session.execute(delete(News).where(News.id.in_(rem_id_list)))

        session.flush()

    rebuild_fts_index()
    print(f"Removed {len(removed_ids)} leaked crime/politics articles:")
    for rid, title, rsn in removed_ids[:20]:
        print(f"  - [{rid}] ({rsn}) {title}")

    print(f"\nRe-classified {len(changed)} articles:")
    food_fixes = [c for c in changed if c[1] == "Food & Drink / Dining"]
    print(f"  Fixed out of Food & Drink / Dining: {len(food_fixes)}")
    for cid, old_c, new_c, title in food_fixes[:25]:
        print(f"  - [{cid}] {old_c} -> {new_c} | {title}")


if __name__ == "__main__":
    reclassify_all()
