"""SQLAlchemy ORM models for Malaysia News History Map v3 (9 tables, SQLite & PostgreSQL)."""
from datetime import datetime, timezone
from sqlalchemy import (
    Boolean,
    Column,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import DeclarativeBase, relationship


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Base(DeclarativeBase):
    pass


class District(Base):
    __tablename__ = "districts"

    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(120), nullable=False)
    state = Column(String(80), nullable=False)
    latitude = Column(Float, nullable=False)
    longitude = Column(Float, nullable=False)
    boundary_ref = Column(String(64), nullable=False, unique=True)

    news_items = relationship("News", back_populates="district")
    places = relationship("Place", back_populates="district")
    weather = relationship("WeatherCache", back_populates="district", uselist=False)

    __table_args__ = (
        Index("idx_districts_state_name", "state", "name"),
    )


class CategoryGroup(Base):
    __tablename__ = "category_groups"

    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(80), nullable=False, unique=True)
    sort_order = Column(Integer, nullable=False, default=1)

    categories = relationship("Category", back_populates="group", order_by="Category.id")


class Category(Base):
    __tablename__ = "categories"

    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(80), nullable=False, unique=True)
    group_id = Column(Integer, ForeignKey("category_groups.id", ondelete="RESTRICT"), nullable=False, index=True)
    color = Column(String(16), nullable=False)
    icon = Column(String(32), nullable=False, default="pin")
    description = Column(Text, nullable=False, default="")

    group = relationship("CategoryGroup", back_populates="categories")
    primary_news = relationship("News", back_populates="primary_category")


class NewsTag(Base):
    """Secondary category tags for a news article (max 2 per news item)."""

    __tablename__ = "news_tags"

    news_id = Column(Integer, ForeignKey("news.id", ondelete="CASCADE"), primary_key=True)
    category_id = Column(Integer, ForeignKey("categories.id", ondelete="CASCADE"), primary_key=True, index=True)

    news = relationship("News", back_populates="tag_links")
    category = relationship("Category")


class News(Base):
    __tablename__ = "news"

    id = Column(Integer, primary_key=True, autoincrement=True)
    title = Column(String(300), nullable=False)
    summary = Column(Text, nullable=False)
    published_date = Column(Date, nullable=False, index=True)
    primary_category_id = Column(
        Integer,
        ForeignKey("categories.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    # Nullable when status == 'needs_location'/'rejected' OR when assigned as state-wide news
    district_id = Column(Integer, ForeignKey("districts.id", ondelete="RESTRICT"), nullable=True, index=True)
    # Canonical state name (populated for BOTH district-level and state-wide news)
    state_name = Column(String(80), nullable=True, index=True)
    place_name = Column(String(200), nullable=True)
    latitude = Column(Float, nullable=True)
    longitude = Column(Float, nullable=True)
    # exact | place | district_center (null when needs_location)
    location_accuracy = Column(String(24), nullable=True)
    source_name = Column(String(120), nullable=False)
    article_url = Column(String(1000), nullable=False, unique=True)
    image_url = Column(String(1000), nullable=True)
    view_count = Column(Integer, nullable=False, default=0)
    is_sample = Column(Boolean, nullable=False, default=False, index=True)
    classification_confidence = Column(Float, nullable=False, default=1.0, index=True)
    # published | needs_location | rejected
    status = Column(String(24), nullable=False, default="published", index=True)
    created_at = Column(DateTime, nullable=False, default=utcnow, index=True)
    updated_at = Column(DateTime, nullable=False, default=utcnow, onupdate=utcnow)

    primary_category = relationship("Category", back_populates="primary_news")
    district = relationship("District", back_populates="news_items")
    tag_links = relationship("NewsTag", back_populates="news", cascade="all, delete-orphan")
    views = relationship("View", back_populates="news", cascade="all, delete-orphan")

    __table_args__ = (
        Index("idx_news_status_district_date", "status", "district_id", "published_date"),
        Index("idx_news_status_primary_cat_date", "status", "primary_category_id", "published_date"),
        Index("idx_news_status_created", "status", "created_at"),
    )


class View(Base):
    """Anonymous view record (no names, emails, or IP addresses stored)."""

    __tablename__ = "views"

    id = Column(Integer, primary_key=True, autoincrement=True)
    news_id = Column(Integer, ForeignKey("news.id", ondelete="CASCADE"), nullable=False, index=True)
    viewed_at = Column(DateTime, nullable=False, default=utcnow, index=True)

    news = relationship("News", back_populates="views")


class Search(Base):
    """Anonymous search record (no names, emails, or IP addresses stored)."""

    __tablename__ = "searches"

    id = Column(Integer, primary_key=True, autoincrement=True)
    keyword = Column(String(120), nullable=False, index=True)
    district_id = Column(Integer, ForeignKey("districts.id", ondelete="SET NULL"), nullable=True, index=True)
    searched_at = Column(DateTime, nullable=False, default=utcnow, index=True)

    district = relationship("District")


class WeatherCache(Base):
    __tablename__ = "weather_cache"

    district_id = Column(Integer, ForeignKey("districts.id", ondelete="CASCADE"), primary_key=True)
    condition = Column(String(60), nullable=False)
    temperature = Column(Float, nullable=False)
    weather_code = Column(Integer, nullable=True)
    is_day = Column(Boolean, nullable=False, default=True)
    sunrise = Column(String(32), nullable=True)
    sunset = Column(String(32), nullable=True)
    fetched_at = Column(DateTime, nullable=False, default=utcnow)

    district = relationship("District", back_populates="weather")


class ImportLog(Base):
    """Audit log for every live import / backfill run per source."""

    __tablename__ = "import_log"

    id = Column(Integer, primary_key=True, autoincrement=True)
    started_at = Column(DateTime, nullable=False, default=utcnow, index=True)
    finished_at = Column(DateTime, nullable=True)
    source = Column(String(140), nullable=False)
    fetched_count = Column(Integer, nullable=False, default=0)
    added_count = Column(Integer, nullable=False, default=0)
    skipped_count = Column(Integer, nullable=False, default=0)
    needs_location_count = Column(Integer, nullable=False, default=0)
    error_message = Column(Text, nullable=True)


class Place(Base):
    """Curated, highly rated Malaysian Tourism, Food, and Culture & Heritage places."""

    __tablename__ = "places"

    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(160), nullable=False)
    # tourism | food | culture
    place_type = Column(String(24), nullable=False, index=True)
    district_id = Column(Integer, ForeignKey("districts.id", ondelete="RESTRICT"), nullable=False, index=True)
    state = Column(String(80), nullable=False, index=True)
    latitude = Column(Float, nullable=False)
    longitude = Column(Float, nullable=False)
    rating = Column(Float, nullable=False, default=4.6, index=True)
    review_count = Column(Integer, nullable=False, default=500)
    summary = Column(Text, nullable=False)
    highlights = Column(String(300), nullable=False, default="")
    best_time = Column(String(120), nullable=False, default="Year-round")
    image_url = Column(String(1000), nullable=True)
    source_url = Column(String(1000), nullable=True)
    created_at = Column(DateTime, nullable=False, default=utcnow)

    district = relationship("District", back_populates="places")

    __table_args__ = (
        Index("idx_places_state_type", "state", "place_type"),
        Index("idx_places_district_type", "district_id", "place_type"),
    )


class User(Base):
    """Registered users and admin stakeholders for authentication gate."""

    __tablename__ = "users"

    id = Column(Integer, primary_key=True, autoincrement=True)
    full_name = Column(String(120), nullable=False)
    email = Column(String(180), nullable=False, unique=True, index=True)
    password_hash = Column(String(256), nullable=False)
    # user | admin
    role = Column(String(20), nullable=False, default="user", index=True)
    is_demo = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime, nullable=False, default=utcnow)


class PasswordResetToken(Base):
    """Single-use expiring 6-digit verification codes for user password resets."""

    __tablename__ = "password_reset_tokens"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    code = Column(String(16), nullable=False)
    expires_at = Column(DateTime, nullable=False, index=True)
    used = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime, nullable=False, default=utcnow)
