"""Print comprehensive v3 database coverage & 13-category / 1,000+ spread statistics."""
from collections import Counter
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sqlalchemy import select
from sqlalchemy.orm import joinedload

from backend.config import FOOD_PRIMARY_CATEGORIES, LOW_CONFIDENCE_THRESHOLD
from backend.db import get_session, init_db
from backend.models import Category, News, NewsTag


def print_stats():
    init_db()
    with get_session() as session:
        rows = session.execute(
            select(News).options(
                joinedload(News.primary_category).joinedload(Category.group),
                joinedload(News.district),
                joinedload(News.tag_links).joinedload(NewsTag.category),
            )
        ).scalars().unique().all()

    published = [r for r in rows if r.status == "published"]
    needs_loc = [r for r in rows if r.status == "needs_location"]
    low_conf = [r for r in published if (r.classification_confidence or 1.0) < LOW_CONFIDENCE_THRESHOLD]
    real_cnt = sum(1 for r in published if not r.is_sample)
    sample_cnt = sum(1 for r in published if r.is_sample)

    by_cat = Counter(r.primary_category.name for r in published if r.primary_category)
    by_group = Counter(
        r.primary_category.group.name
        for r in published
        if r.primary_category and r.primary_category.group
    )
    by_state = Counter(
        (r.district.state if r.district else r.state_name)
        for r in published
        if (r.district or r.state_name)
    )
    by_district = Counter((r.district.state, r.district.name) for r in published if r.district)
    state_wide_cnt = sum(1 for r in published if r.district_id is None and r.state_name)
    by_year = Counter(r.published_date.year for r in published)

    food_districts = {
        r.district_id
        for r in published
        if r.district_id and r.primary_category and r.primary_category.name in FOOD_PRIMARY_CATEGORIES
    }
    districts_5plus = sum(1 for c in by_district.values() if c >= 5)
    group_bc_total = by_group.get("Food and lifestyle", 0) + by_group.get("Entertainment and features", 0)

    print("=== Malaysia News History Map v3 — Database Coverage ===")
    print(f"Total Published: {len(published)} (Real: {real_cnt}, Sample: {sample_cnt}, District: {len(published) - state_wide_cnt}, State-wide: {state_wide_cnt})")
    print(f"Needs Location Queue: {len(needs_loc)} | Low-Confidence Review: {len(low_conf)}")
    print(f"States & Territories: {len(by_state)} / 16 (min/state: {min(by_state.values()) if by_state else 0}, target >= 20)")
    print(f"Districts >= 5 items: {districts_5plus} (target >= 60)")
    print(f"Food-category districts: {len(food_districts)} (target >= 40)")
    print(f"Group B + Group C total: {group_bc_total} (target >= 300)")

    print("\nBy Category Group:")
    for k, v in sorted(by_group.items()):
        print(f"  {k:<30} {v}")

    print("\nBy Category (target >= 50 each):")
    for k, v in sorted(by_cat.items()):
        print(f"  {k:<30} {v}")

    print("\nBy State (target >= 20 each):")
    for k, v in sorted(by_state.items()):
        print(f"  {k:<22} {v}")

    print("\nBy Year:")
    for k, v in sorted(by_year.items()):
        print(f"  {k:<8} {v}")


if __name__ == "__main__":
    print_stats()
