"""Delete ALL sample news articles (is_sample=True or sample:// URLs) and keep 100% real data."""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sqlalchemy import delete, func, or_, select

from backend.db import get_session, init_db, rebuild_fts_index
from backend.models import Category, District, ImportLog, News, NewsTag, View


def purge_all_samples() -> None:
    init_db()
    with get_session() as session:
        sample_ids = session.execute(
            select(News.id).where(
                or_(News.is_sample.is_(True), News.article_url.like("sample://%"))
            )
        ).scalars().all()

        if sample_ids:
            # Clean up child rows explicitly for safety across SQLite/Postgres
            session.execute(delete(NewsTag).where(NewsTag.news_id.in_(sample_ids)))
            session.execute(delete(View).where(View.news_id.in_(sample_ids)))
            session.execute(delete(News).where(News.id.in_(sample_ids)))

        # Remove sample-seed import log entries
        removed_logs = session.execute(
            delete(ImportLog).where(ImportLog.source.like("%Sample Items%"))
        ).rowcount

        session.flush()

        # Report remaining real counts
        pub_real = session.execute(
            select(func.count(News.id)).where(News.status == "published", News.is_sample.is_(False))
        ).scalar_one()
        pub_sample = session.execute(
            select(func.count(News.id)).where(News.is_sample.is_(True))
        ).scalar_one()
        rej_real = session.execute(
            select(func.count(News.id)).where(News.status == "needs_location")
        ).scalar_one()

        print(f"Purged {len(sample_ids)} sample news items and {removed_logs} sample import_log entries.")
        print(f"Remaining -> Published Real: {pub_real} | Sample: {pub_sample} | Needs Location: {rej_real}")

        # Show real breakdown by State and Category
        print("\nReal Published by State:")
        d_rows = session.execute(
            select(District.state, func.count(News.id))
            .join(District, News.district_id == District.id)
            .where(News.status == "published")
            .group_by(District.state)
        ).all()
        sw_rows = session.execute(
            select(News.state_name, func.count(News.id))
            .where(News.status == "published", News.district_id.is_(None), News.state_name.is_not(None))
            .group_by(News.state_name)
        ).all()
        state_map = {}
        for s, c in d_rows:
            state_map[s] = state_map.get(s, 0) + int(c)
        for s, c in sw_rows:
            state_map[s] = state_map.get(s, 0) + int(c)
        for s in sorted(state_map):
            print(f"  {s:22s} {state_map[s]}")

        print("\nReal Published by Category:")
        cat_rows = session.execute(
            select(Category.name, func.count(News.id))
            .join(News, News.primary_category_id == Category.id)
            .where(News.status == "published")
            .group_by(Category.name)
            .order_by(func.count(News.id).desc())
        ).all()
        for cname, ccnt in cat_rows:
            print(f"  {cname:30s} {ccnt}")

    rebuild_fts_index()
    print("\nFTS5 index rebuilt cleanly.")


if __name__ == "__main__":
    purge_all_samples()
