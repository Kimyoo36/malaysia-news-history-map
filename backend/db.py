"""Database engine, session management, and full-text index setup (SQLite / PostgreSQL)."""
from contextlib import contextmanager
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import sessionmaker

from backend.config import DATA_DIR, DATABASE_URL
from backend.models import Base

DATA_DIR.mkdir(parents=True, exist_ok=True)

IS_SQLITE = DATABASE_URL.startswith("sqlite")

engine_kwargs = {"future": True, "pool_pre_ping": True}
if IS_SQLITE:
    engine_kwargs["connect_args"] = {"check_same_thread": False}

engine = create_engine(DATABASE_URL, **engine_kwargs)

if IS_SQLITE:
    @event.listens_for(engine, "connect")
    def _enable_sqlite_pragmas(dbapi_connection, _connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON;")
        cursor.execute("PRAGMA journal_mode=WAL;")
        cursor.execute("PRAGMA synchronous=NORMAL;")
        cursor.close()

SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)


def _setup_fulltext_index() -> None:
    """Create full-text search index on news(title, summary) for SQLite FTS5 or PostgreSQL GIN."""
    with engine.begin() as conn:
        if IS_SQLITE:
            conn.execute(text("""
                CREATE VIRTUAL TABLE IF NOT EXISTS news_fts
                USING fts5(title, summary, content='news', content_rowid='id');
            """))
            conn.execute(text("""
                CREATE TRIGGER IF NOT EXISTS news_fts_ai AFTER INSERT ON news BEGIN
                    INSERT INTO news_fts(rowid, title, summary)
                    VALUES (new.id, new.title, new.summary);
                END;
            """))
            conn.execute(text("""
                CREATE TRIGGER IF NOT EXISTS news_fts_ad AFTER DELETE ON news BEGIN
                    INSERT INTO news_fts(news_fts, rowid, title, summary)
                    VALUES ('delete', old.id, old.title, old.summary);
                END;
            """))
            conn.execute(text("""
                CREATE TRIGGER IF NOT EXISTS news_fts_au AFTER UPDATE ON news BEGIN
                    INSERT INTO news_fts(news_fts, rowid, title, summary)
                    VALUES ('delete', old.id, old.title, old.summary);
                    INSERT INTO news_fts(rowid, title, summary)
                    VALUES (new.id, new.title, new.summary);
                END;
            """))
        else:
            conn.execute(text("""
                CREATE INDEX IF NOT EXISTS idx_news_fts
                ON news USING GIN (
                    to_tsvector('english', coalesce(title, '') || ' ' || coalesce(summary, ''))
                );
            """))


def rebuild_fts_index() -> None:
    """Rebuild SQLite FTS5 index from the news table (idempotent)."""
    if IS_SQLITE:
        with engine.begin() as conn:
            conn.execute(text("INSERT INTO news_fts(news_fts) VALUES('rebuild');"))


def _ensure_column_migrations() -> None:
    """Safely add new optional columns to existing SQLite / PostgreSQL databases."""
    with engine.begin() as conn:
        if IS_SQLITE:
            cols = {
                row[1]
                for row in conn.execute(text("PRAGMA table_info(news);")).fetchall()
            }
            if "image_url" not in cols:
                conn.execute(text("ALTER TABLE news ADD COLUMN image_url VARCHAR(1000);"))
            if "state_name" not in cols:
                conn.execute(text("ALTER TABLE news ADD COLUMN state_name VARCHAR(80);"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_news_state_name ON news (state_name);"))
            conn.execute(text("""
                UPDATE news
                SET state_name = (SELECT state FROM districts WHERE districts.id = news.district_id)
                WHERE district_id IS NOT NULL AND (state_name IS NULL OR state_name = '');
            """))
        else:
            conn.execute(
                text("ALTER TABLE news ADD COLUMN IF NOT EXISTS image_url VARCHAR(1000);")
            )
            conn.execute(
                text("ALTER TABLE news ADD COLUMN IF NOT EXISTS state_name VARCHAR(80);")
            )
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_news_state_name ON news (state_name);"))
            conn.execute(text("""
                UPDATE news
                SET state_name = d.state
                FROM districts d
                WHERE news.district_id = d.id AND (news.state_name IS NULL OR news.state_name = '');
            """))


def init_db() -> None:
    """Create all tables, safe column migrations, standard indexes, and full-text search index."""
    Base.metadata.create_all(bind=engine)
    _ensure_column_migrations()
    _setup_fulltext_index()


@contextmanager
def get_session():
    session = SessionLocal()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
