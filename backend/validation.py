"""Validation rules for inserting or importing news items (13 categories + max 2 secondary tags)."""
from datetime import date, datetime
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.config import (
    MALAYSIA_LAT_MAX,
    MALAYSIA_LAT_MIN,
    MALAYSIA_LON_MAX,
    MALAYSIA_LON_MIN,
    get_rolling_5yr_window,
)
from backend.models import Category, District, News, NewsTag, utcnow

VALID_ACCURACIES = {"exact", "place", "district_center", "state_wide"}
VALID_STATUSES = {"published", "needs_location", "rejected"}


class ValidationError(Exception):
    """Raised when a news item violates data or schema rules."""

    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def is_valid_url(url: str, *, allow_sample_scheme: bool = False) -> bool:
    if not url or not isinstance(url, str):
        return False
    url = url.strip()
    if len(url) > 1000 or " " in url:
        return False
    if allow_sample_scheme and url.startswith("sample://"):
        return len(url) > len("sample://")
    try:
        parsed = urlparse(url)
    except ValueError:
        return False
    if parsed.scheme not in ("http", "https"):
        return False
    if not parsed.netloc or "." not in parsed.netloc:
        return False
    return True


def parse_published_date(raw: Any) -> date:
    if isinstance(raw, date) and not isinstance(raw, datetime):
        parsed = raw
    elif isinstance(raw, datetime):
        parsed = raw.date()
    elif isinstance(raw, str):
        text = raw.strip()
        if not text:
            raise ValidationError("published_date is required.")
        parsed = None
        for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%d-%m-%Y", "%d/%m/%Y"):
            try:
                parsed = datetime.strptime(text[:10], fmt).date()
                break
            except ValueError:
                continue
        if parsed is None:
            try:
                parsed = datetime.fromisoformat(text.replace("Z", "+00:00")).date()
            except ValueError as exc:
                raise ValidationError(
                    "published_date must be a valid date in YYYY-MM-DD format."
                ) from exc
    else:
        raise ValidationError("published_date is required.")

    min_date, max_date = get_rolling_5yr_window()
    if parsed < min_date or parsed > max_date:
        raise ValidationError(
            f"published_date ({parsed.isoformat()}) must be within the rolling 5-year window "
            f"({min_date.isoformat()} to {max_date.isoformat()})."
        )
    return parsed


def _resolve_single_category(session: Session, raw: Any) -> Optional[Category]:
    if raw is None or str(raw).strip() == "":
        return None
    if isinstance(raw, int) or str(raw).strip().isdigit():
        return session.get(Category, int(raw))
    name = str(raw).strip().lower()
    # Exact match first, then friendly prefix match (e.g. "Food & Drink" -> "Food & Drink / Dining")
    cat = session.execute(
        select(Category).where(func.lower(Category.name) == name)
    ).scalar_one_or_none()
    if cat:
        return cat
    return session.execute(
        select(Category).where(func.lower(Category.name).like(f"{name}%"))
    ).scalars().first()


def _resolve_primary_category(session: Session, data: Dict[str, Any]) -> Category:
    raw = (
        data.get("primary_category_id")
        if data.get("primary_category_id") not in (None, "")
        else data.get("category_id")
        if data.get("category_id") not in (None, "")
        else data.get("primary_category")
        or data.get("category")
        or data.get("category_name")
    )
    cat = _resolve_single_category(session, raw)
    if not cat:
        raise ValidationError(f"Valid primary category is required (received: '{raw}').")
    return cat


def _resolve_secondary_tags(
    session: Session, data: Dict[str, Any], primary_cat_id: int
) -> List[Category]:
    raw_tags = (
        data.get("secondary_tag_ids")
        or data.get("secondary_tags")
        or data.get("tags")
        or []
    )
    if isinstance(raw_tags, str):
        raw_tags = [t.strip() for t in raw_tags.split(",") if t.strip()]
    if not isinstance(raw_tags, list):
        return []

    resolved: List[Category] = []
    seen = {primary_cat_id}
    for entry in raw_tags:
        cat = _resolve_single_category(session, entry)
        if cat and cat.id not in seen:
            resolved.append(cat)
            seen.add(cat.id)
        if len(resolved) >= 2:
            break
    return resolved


def _resolve_district(session: Session, data: Dict[str, Any]) -> Optional[District]:
    district_id = data.get("district_id")
    district_name = data.get("district") or data.get("district_name")
    state_name = data.get("state")

    if district_id is not None and str(district_id).strip() != "":
        try:
            district = session.get(District, int(district_id))
        except (TypeError, ValueError) as exc:
            raise ValidationError("Invalid district_id.") from exc
        if district:
            return district
        raise ValidationError(f"Unknown district_id: {district_id}")

    if district_name and isinstance(district_name, str) and district_name.strip():
        stmt = select(District).where(
            func.lower(District.name) == district_name.strip().lower()
        )
        if state_name and isinstance(state_name, str) and state_name.strip():
            stmt = stmt.where(func.lower(District.state) == state_name.strip().lower())
        matches = session.execute(stmt).scalars().all()
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            raise ValidationError(
                f"Ambiguous district '{district_name}'; please also provide state."
            )
        raise ValidationError(f"Unknown district: '{district_name}'")

    return None


def validate_and_build_news(
    session: Session,
    data: Dict[str, Any],
    *,
    check_duplicate_url: bool = True,
    allow_needs_location: bool = False,
) -> News:
    """Validate incoming news fields and return an unsaved News ORM object (with up to 2 tags)."""
    title = str(data.get("title") or "").strip()
    if not title:
        raise ValidationError("title is required.")
    if len(title) > 300:
        title = title[:297].rstrip() + "..."

    summary = str(data.get("summary") or "").strip()
    if len(summary) < 20:
        raise ValidationError("summary is required (2-3 sentences describing the article).")

    source_name = str(data.get("source_name") or data.get("source") or "").strip()
    if not source_name:
        raise ValidationError("source_name is required.")

    is_sample = bool(data.get("is_sample", False))
    if not is_sample:
        from backend.location_matcher import check_malaysia_relevance, is_crime_news, is_political_news

        is_pol, pol_reason = is_political_news(title, summary)
        if is_pol:
            raise ValidationError(
                f"Politics excluded: political articles are not included on this map ({pol_reason}).",
                status_code=400,
            )

        is_cr, cr_reason = is_crime_news(title, summary)
        if is_cr:
            raise ValidationError(
                f"Crime excluded: crime articles are not included on this map ({cr_reason}).",
                status_code=400,
            )

        extra_loc_hint = " ".join(
            str(data.get(k) or "") for k in ("district", "district_name", "state", "place_name", "location")
        ).strip()
        is_my, my_reason = check_malaysia_relevance(
            title,
            summary,
            body=extra_loc_hint,
            source_name=source_name,
        )
        if not is_my:
            raise ValidationError(
                f"Malaysia news only: global/non-Malaysian articles are excluded ({my_reason}).",
                status_code=400,
            )

    article_url = str(data.get("article_url") or data.get("url") or "").strip()
    if not is_valid_url(article_url, allow_sample_scheme=is_sample):
        raise ValidationError("A valid http:// or https:// article_url is required.")

    raw_image_url = str(data.get("image_url") or "").strip()
    image_url = raw_image_url if is_valid_url(raw_image_url) else None

    if check_duplicate_url:
        existing = session.execute(
            select(News.id).where(News.article_url == article_url)
        ).scalar_one_or_none()
        if existing is not None:
            raise ValidationError(
                "Duplicate article_url: this article is already in the database.",
                status_code=409,
            )

    published_date = parse_published_date(data.get("published_date") or data.get("date"))
    primary_cat = _resolve_primary_category(session, data)
    secondary_cats = _resolve_secondary_tags(session, data, primary_cat.id)

    try:
        confidence = float(data.get("classification_confidence", 1.0))
        confidence = max(0.0, min(1.0, confidence))
    except (TypeError, ValueError):
        confidence = 1.0

    requested_status = str(data.get("status") or "published").strip().lower()
    if requested_status not in VALID_STATUSES:
        requested_status = "published"

    district = _resolve_district(session, data)
    place_name = str(data.get("place_name") or data.get("location") or "").strip()

    raw_lat = data.get("latitude")
    raw_lon = data.get("longitude")
    has_coords = (
        raw_lat is not None
        and raw_lon is not None
        and str(raw_lat).strip() != ""
        and str(raw_lon).strip() != ""
    )

    created_at = data.get("created_at") or utcnow()

    if district is None:
        # Allow explicit state-wide news assignment (appears in State view, not inside individual districts)
        requested_scope = str(data.get("scope") or "").strip().lower()
        raw_state = str(data.get("state") or data.get("state_name") or "").strip()
        if raw_state and (requested_scope == "state" or str(data.get("location_accuracy") or "").lower() == "state_wide"):
            st_districts = session.execute(
                select(District).where(func.lower(District.state) == raw_state.lower())
            ).scalars().all()
            if not st_districts:
                raise ValidationError(f"Unknown Malaysian state: '{raw_state}'")
            canonical_state = st_districts[0].state
            st_lat = round(sum(d.latitude for d in st_districts) / len(st_districts), 5)
            st_lon = round(sum(d.longitude for d in st_districts) / len(st_districts), 5)
            news = News(
                title=title,
                summary=summary,
                published_date=published_date,
                primary_category_id=primary_cat.id,
                district_id=None,
                state_name=canonical_state,
                place_name=place_name or f"{canonical_state} (State-wide)",
                latitude=st_lat,
                longitude=st_lon,
                location_accuracy="state_wide",
                source_name=source_name,
                article_url=article_url,
                image_url=image_url,
                view_count=0,
                is_sample=is_sample,
                classification_confidence=confidence,
                status=requested_status if requested_status != "needs_location" else "published",
                created_at=created_at,
                updated_at=created_at,
            )
            news.tag_links = [NewsTag(category_id=c.id) for c in secondary_cats]
            return news

        if allow_needs_location or requested_status == "needs_location":
            news = News(
                title=title,
                summary=summary,
                published_date=published_date,
                primary_category_id=primary_cat.id,
                district_id=None,
                state_name=None,
                place_name=place_name or None,
                latitude=None,
                longitude=None,
                location_accuracy=None,
                source_name=source_name,
                article_url=article_url,
                image_url=image_url,
                view_count=0,
                is_sample=is_sample,
                classification_confidence=confidence,
                status="needs_location",
                created_at=created_at,
                updated_at=utcnow(),
            )
            news.tag_links = [NewsTag(category_id=c.id) for c in secondary_cats]
            return news
        raise ValidationError("A clear location with district (or district_id) or state is required.")

    if has_coords:
        try:
            latitude = float(raw_lat)
            longitude = float(raw_lon)
        except (TypeError, ValueError) as exc:
            raise ValidationError("Exact numeric latitude and longitude are required.") from exc
        if not (MALAYSIA_LAT_MIN <= latitude <= MALAYSIA_LAT_MAX) or not (
            MALAYSIA_LON_MIN <= longitude <= MALAYSIA_LON_MAX
        ):
            raise ValidationError(
                f"Coordinates ({latitude}, {longitude}) are outside Malaysia bounds."
            )
        accuracy = str(data.get("location_accuracy") or "exact").strip().lower()
        if accuracy not in VALID_ACCURACIES:
            accuracy = "exact"
        if not place_name:
            place_name = f"{district.name}, {district.state}"
            accuracy = "district_center"
    else:
        latitude = district.latitude
        longitude = district.longitude
        place_name = place_name or f"{district.name}, {district.state}"
        accuracy = "district_center"

    view_count = 0
    if data.get("view_count") is not None:
        try:
            view_count = max(0, int(data["view_count"]))
        except (TypeError, ValueError):
            view_count = 0

    news = News(
        title=title,
        summary=summary,
        published_date=published_date,
        primary_category_id=primary_cat.id,
        district_id=district.id,
        state_name=district.state,
        place_name=place_name,
        latitude=latitude,
        longitude=longitude,
        location_accuracy=accuracy,
        source_name=source_name,
        article_url=article_url,
        image_url=image_url,
        view_count=view_count,
        is_sample=is_sample,
        classification_confidence=confidence,
        status=requested_status if requested_status != "needs_location" else "published",
        created_at=created_at,
        updated_at=created_at,
    )
    news.tag_links = [NewsTag(category_id=c.id) for c in secondary_cats]
    return news
