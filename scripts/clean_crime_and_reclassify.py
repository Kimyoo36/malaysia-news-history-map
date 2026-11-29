"""Purge any remaining leaked crime/police/court or political real articles across
ALL categories, and reclassify remaining real articles with the whole-word regex
classifier so criminal/unrelated articles never land in Transport & Infrastructure."""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sqlalchemy import func, select

from backend.db import get_session, init_db, rebuild_fts_index
from backend.location_matcher import is_crime_news, is_political_news
from backend.models import Category, News
from scripts.reclassify_db import reclassify_real_articles


def clean_and_reclassify() -> None:
    init_db()
    del_crime = 0
    del_pol = 0

    with get_session() as session:
        real_rows = session.execute(
            select(News).where(News.is_sample.is_(False))
        ).scalars().all()

        for item in real_rows:
            is_cr, cr_rsn = is_crime_news(item.title, item.summary)
            if is_cr:
                session.delete(item)
                del_crime += 1
                continue
            is_pol, pol_rsn = is_political_news(item.title, item.summary)
            if is_pol:
                session.delete(item)
                del_pol += 1
                continue
        session.flush()

    print(f"Purged leaked real articles: -{del_crime} crime/police/court, -{del_pol} political.")
    reclassify_real_articles()
    rebuild_fts_index()

    with get_session() as session:
        t_cat = session.execute(
            select(Category).where(Category.name == "Transport & Infrastructure")
        ).scalar_one()
        t_real = session.execute(
            select(News)
            .where(
                News.status == "published",
                News.primary_category_id == t_cat.id,
                News.is_sample.is_(False),
            )
            .order_by(News.id.desc())
        ).scalars().all()
        pub_total = session.execute(
            select(func.count(News.id)).where(News.status == "published")
        ).scalar_one()

    print(f"Total published now: {pub_total} | Real Transport & Infrastructure now: {len(t_real)}")
    for r in t_real[:15]:
        print(f"  [TI #{r.id}] {r.title[:90]}")


if __name__ == "__main__":
    clean_and_reclassify()
