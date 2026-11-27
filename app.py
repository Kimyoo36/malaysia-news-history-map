"""Main entry point for the Malaysia Local News History Map web application
with automatic 15-minute live news import scheduler."""
import asyncio
import os
from pathlib import Path
import sys
import threading

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sqlalchemy import func, select
import tornado.httpserver
import tornado.ioloop

from backend.config import DATABASE_URL, HOST, LIVE_IMPORT_INTERVAL_MINUTES, PORT
from backend.db import get_session, init_db
from backend.handlers import broadcast_live_update, make_app
from backend.importer import run_live_import
from backend.models import District, News, Place, utcnow
from scripts.seed_db import seed_database
from scripts.seed_places import seed_places


def ensure_initialized() -> None:
    init_db()
    with get_session() as session:
        district_count = session.execute(select(func.count(District.id))).scalar_one()
        news_count = session.execute(
            select(func.count(News.id)).where(News.status == "published")
        ).scalar_one()
        places_count = session.execute(select(func.count(Place.id))).scalar_one()
    if district_count == 0 or news_count < 1000:
        print("Ensuring initial 1,000+ database seed...")
        seed_database()
    if places_count == 0:
        seed_places()


def _schedule_live_import() -> None:
    """Trigger the live RSS/GDELT importer on a background thread without blocking Tornado."""
    def _worker():
        def _on_pub(ids):
            broadcast_live_update({
                "count": len(ids),
                "ids": ids,
                "server_time": utcnow().isoformat() + "Z",
            })

        res = run_live_import(on_published=_on_pub)
        if not res.get("skipped_locked"):
            print(
                f"[Live Import] +{res.get('total_added', 0)} published, "
                f"+{res.get('total_needs_location', 0)} needs_location, "
                f"{res.get('total_skipped', 0)} skipped."
            )

    threading.Thread(target=_worker, daemon=True).start()


async def serve() -> None:
    ensure_initialized()
    app = make_app()
    server = tornado.httpserver.HTTPServer(app)
    server.listen(PORT, address=HOST)

    # Automatic 15-minute live news import scheduler
    enable_scheduler = os.environ.get("DISABLE_SCHEDULER", "0") != "1"
    if enable_scheduler:
        interval_ms = max(1, LIVE_IMPORT_INTERVAL_MINUTES) * 60 * 1000
        scheduler = tornado.ioloop.PeriodicCallback(_schedule_live_import, interval_ms)
        scheduler.start()
        # Run a gentle initial live import pass 8 seconds after startup
        tornado.ioloop.IOLoop.current().call_later(8.0, _schedule_live_import)

    db_kind = "PostgreSQL" if DATABASE_URL.startswith("postgresql") else "SQLite"
    print(
        f"Malaysia Local News History Map running at http://{HOST}:{PORT} "
        f"(DB: {db_kind}, Live Import: every {LIVE_IMPORT_INTERVAL_MINUTES}m)"
    )
    print(f"Owner Admin Dashboard: http://{HOST}:{PORT}/admin")
    await asyncio.Event().wait()


if __name__ == "__main__":
    try:
        asyncio.run(serve())
    except KeyboardInterrupt:
        print("\nServer stopped.")
