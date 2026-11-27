"""Purge all Politics articles (real & sample, published & rejected) and remove
the Politics category from data/malaysia_news.db."""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sqlalchemy import delete, func, select

from backend.db import get_session, init_db, rebuild_fts_index
from backend.location_matcher import is_political_news
from backend.models import Category, News, NewsTag


def purge_politics() -> None:
    init_db()
    removed_cat_news = 0
    removed_detected_news = 0
    removed_cat_row = False

    with get_session() as session:
        pol_cat = session.execute(
            select(Category).where(func.lower(Category.name) == "politics")
        ).scalar_one_or_none()

        # 1. Delete secondary tags referencing Politics
        if pol_cat:
            session.execute(delete(NewsTag).where(NewsTag.category_id == pol_cat.id))

        # 2. Scan all news rows and delete Politics-categorized or politically detected items
        all_news = session.execute(select(News)).scalars().all()
        for item in all_news:
            if pol_cat and item.primary_category_id == pol_cat.id:
                session.delete(item)
                removed_cat_news += 1
                continue
            if not item.is_sample:
                is_pol, _ = is_political_news(item.title, item.summary)
                if is_pol:
                    session.delete(item)
                    removed_detected_news += 1

        session.flush()

        # 3. Delete the Politics category itself
        if pol_cat:
            session.delete(pol_cat)
            removed_cat_row = True

        session.flush()
        remaining_pub = session.execute(
            select(func.count(News.id)).where(News.status == "published")
        ).scalar_one()
        remaining_real = session.execute(
            select(func.count(News.id)).where(News.status == "published", News.is_sample.is_(False))
        ).scalar_one()
        remaining_rej = session.execute(
            select(func.count(News.id)).where(News.status.in_(("rejected", "needs_location")))
        ).scalar_one()
        remaining_cats = session.execute(select(func.count(Category.id))).scalar_one()

    rebuild_fts_index()
    print(
        f"Politics purge complete: removed {removed_cat_news} Politics-category items + "
        f"{removed_detected_news} additional political articles; Politics category deleted={removed_cat_row}."
    )
    print(
        f"Database now has: {remaining_cats} categories, {remaining_pub} published articles "
        f"({remaining_real} real), {remaining_rej} rejected/unlocated."
    )


if __name__ == "__main__":
    purge_politics()
