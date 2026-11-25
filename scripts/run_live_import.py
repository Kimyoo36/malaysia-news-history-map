"""Run the live news import pipeline (Malaysian RSS feeds + GDELT) from the CLI."""
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.db import init_db
from backend.importer import run_live_import


if __name__ == "__main__":
    init_db()
    result = run_live_import()
    print(json.dumps(result, indent=2, ensure_ascii=False))
