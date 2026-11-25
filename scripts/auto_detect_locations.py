"""CLI script to automatically read queued needs_location articles, extract/geocode
their Malaysian places via DOSM Point-in-Polygon, and publish them onto the map."""
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.db import init_db
from backend.importer import auto_detect_needs_location_queue

if __name__ == "__main__":
    init_db()
    res = auto_detect_needs_location_queue(reject_foreign=True)
    print(
        f"Processed {res['processed']} queued articles: "
        f"{res['published_count']} auto-published to map, "
        f"{res['rejected_foreign_count']} non-Malaysian rejected, "
        f"{res['still_waiting_count']} still waiting."
    )
    for d in res["details"]:
        outcome = d.get("outcome") or d.get("action")
        if outcome == "published":
            print(f"  [PUBLISHED] #{d['id']} {d['title'][:65]} -> {d['place_name']} ({d['district_name']}, {d['state']}) [{d['method']}]")
        elif outcome == "rejected_foreign":
            print(f"  [FOREIGN]   #{d['id']} {d['title'][:65]} -> {d['reason']}")
        else:
            print(f"  [WAITING]   #{d['id']} {d['title'][:65]} -> {d['reason']}")
