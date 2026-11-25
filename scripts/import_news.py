"""CLI script to import real Malaysia news articles from a CSV or JSON file.

Usage:
    python scripts/import_news.py data/sample_import.csv
    python scripts/import_news.py data/sample_import.json --dry-run
"""
import argparse
import csv
import json
from pathlib import Path
import sys
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sqlalchemy.exc import IntegrityError

from backend.db import get_session, init_db
from backend.validation import ValidationError, validate_and_build_news


def load_records(file_path: Path) -> List[Dict[str, Any]]:
    suffix = file_path.suffix.lower()
    if suffix == ".csv":
        with file_path.open("r", encoding="utf-8-sig", newline="") as f:
            return list(csv.DictReader(f))
    if suffix == ".json":
        data = json.loads(file_path.read_text(encoding="utf-8"))
        if isinstance(data, list):
            return data
        if isinstance(data, dict) and isinstance(data.get("items"), list):
            return data["items"]
        raise ValueError("JSON file must contain a top-level list or {\"items\": [...]}.")
    raise ValueError(f"Unsupported file type '{suffix}'. Use .csv or .json.")


def import_file(file_path: Path, dry_run: bool = False) -> int:
    init_db()
    records = load_records(file_path)
    inserted = 0
    needs_location = 0
    rejected = []
    seen_urls = set()

    with get_session() as session:
        for idx, rec in enumerate(records, start=1):
            url_val = str(rec.get("article_url") or rec.get("url") or "").strip()
            if url_val and url_val in seen_urls:
                rejected.append((idx, rec.get("title"), "Duplicate URL inside input file."))
                continue
            try:
                news_obj = validate_and_build_news(
                    session, rec, check_duplicate_url=True, allow_needs_location=True
                )
                if not dry_run:
                    session.add(news_obj)
                    session.flush()
                seen_urls.add(news_obj.article_url)
                if news_obj.status == "needs_location":
                    needs_location += 1
                else:
                    inserted += 1
            except ValidationError as exc:
                rejected.append((idx, rec.get("title"), exc.message))
            except IntegrityError:
                session.rollback()
                rejected.append((idx, rec.get("title"), "Duplicate article_url in database."))

        if dry_run:
            session.rollback()

    mode = "[DRY RUN] " if dry_run else ""
    print(
        f"{mode}Processed {len(records)} rows from {file_path.name}: "
        f"{inserted} published, {needs_location} needs_location, {len(rejected)} rejected."
    )
    for row_num, title, reason in rejected:
        print(f"  Row {row_num} ({title or 'untitled'}): REJECTED - {reason}")
    return inserted


def main():
    parser = argparse.ArgumentParser(description="Import validated local news into the Malaysia News Map database.")
    parser.add_argument("file", type=Path, help="Path to a .csv or .json file.")
    parser.add_argument("--dry-run", action="store_true", help="Validate rows without writing to the database.")
    args = parser.parse_args()

    if not args.file.exists():
        raise SystemExit(f"File not found: {args.file}")
    import_file(args.file, dry_run=args.dry_run)


if __name__ == "__main__":
    main()
