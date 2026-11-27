"""Purge all Crime articles (real & sample, published & rejected), remove the Crime
category, seed the new Transport & Infrastructure category, and reclassify real
articles so Malaysian transport/infrastructure news lands in the new category."""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sqlalchemy import delete, func, select

from backend.db import get_session, init_db, rebuild_fts_index
from backend.location_matcher import is_crime_news
from backend.models import Category, News, NewsTag
from scripts.reclassify_db import reclassify_real_articles
from scripts.seed_db import seed_database


def replace_crime_with_transport() -> None:
    init_db()
    removed_cat_news = 0
    removed_detected_news = 0
    removed_cat_row = False

    with get_session() as session:
        crime_cat = session.execute(
            select(Category).where(func.lower(Category.name) == "crime")
        ).scalar_one_or_none()

        if crime_cat:
            session.execute(delete(NewsTag).where(NewsTag.category_id == crime_cat.id))

        all_news = session.execute(select(News)).scalars().all()
        for item in all_news:
            if crime_cat and item.primary_category_id == crime_cat.id:
                session.delete(item)
                removed_cat_news += 1
                continue
            if not item.is_sample:
                is_cr, _ = is_crime_news(item.title, item.summary)
                if is_cr:
                    session.delete(item)
                    removed_detected_news += 1

        session.flush()
        if crime_cat:
            session.delete(crime_cat)
            removed_cat_row = True
        session.flush()

    print(
        f"Crime purge complete: removed {removed_cat_news} Crime-category items + "
        f"{removed_detected_news} additional crime articles; Crime category deleted={removed_cat_row}."
    )

    # Seed new Transport & Infrastructure category + balanced sample coverage
    seed_database()
    # Reclassify remaining real articles so transport/infrastructure news moves into the new category
    reclassify_real_articles()
    rebuild_fts_index()

    with get_session() as session:
        t_cat = session.execute(
            select(Category).where(Category.name == "Transport & Infrastructure")
        ).scalar_one()
        t_total = session.execute(
            select(func.count(News.id)).where(News.status == "published", News.primary_category_id == t_cat.id)
        ).scalar_one()
        t_real = session.execute(
            select(func.count(News.id)).where(
                News.status == "published",
                News.primary_category_id == t_cat.id,
                News.is_sample.is_(False),
            )
        ).scalar_one()
        pub_total = session.execute(select(func.count(News.id)).where(News.status == "published")).scalar_one()
        cat_total = session.execute(select(func.count(Category.id))).scalar_one()

    print(
        f"Database now has: {cat_total} categories, {pub_total} published articles; "
        f"Transport & Infrastructure = {t_total} ({t_real} real)."
    )


if __name__ == "__main__":
    replace_crime_with_transport()
