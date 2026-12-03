"""Tornado REST API, SSE live-update stream, 13-category filters, and Admin Review Queue handlers."""
import asyncio
from collections import Counter
import csv
from datetime import date, datetime, timedelta
import hmac
import io
import json
import secrets
import time
from typing import Any, Dict, List, Optional, Set, Tuple

from sqlalchemy import func, or_, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload, selectinload
import tornado.ioloop
import tornado.web

from backend.auth import (
    DEMO_ADMIN_EMAIL,
    DEMO_ADMIN_NAME,
    authenticate_user,
    hash_password,
    is_valid_email,
    normalize_email,
    serialize_user,
)
from backend.config import (
    ADMIN_PASSWORD,
    COOKIE_SECRET,
    FOOD_EXTENDED_CATEGORIES,
    FOOD_PRIMARY_CATEGORIES,
    GEOJSON_PATH,
    LIVE_IMPORT_INTERVAL_MINUTES,
    LOW_CONFIDENCE_THRESHOLD,
    STATES_GEOJSON_PATH,
    STATIC_DIR,
    get_rolling_5yr_window,
)
from backend.db import IS_SQLITE, get_session
from backend.importer import auto_detect_needs_location_queue, run_live_import
from backend.location_matcher import has_food_signal
from backend.models import Category, CategoryGroup, District, ImportLog, News, NewsTag, PasswordResetToken, Place, Search, User, View, utcnow
from backend.search_utils import is_safe_search_keyword, match_fields_fuzzy, normalize_keyword
from backend.validation import ValidationError, validate_and_build_news
from backend.weather import get_batch_weather, get_weather_for_coords, get_weather_for_district


WINDOW_DELTAS = {
    "24h": timedelta(hours=24),
    "7d": timedelta(days=7),
    "30d": timedelta(days=30),
}

_SSE_CLIENTS: Set["LiveStreamHandler"] = set()


def broadcast_live_update(payload: Dict[str, Any]) -> None:
    """Thread-safe SSE broadcast to all connected browsers."""
    msg = f"event: news_update\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
    loop = tornado.ioloop.IOLoop.current(instance=False)

    def _deliver():
        dead = []
        for client in list(_SSE_CLIENTS):
            try:
                client.write(msg)
                client.flush()
            except Exception:
                dead.append(client)
        for d in dead:
            _SSE_CLIENTS.discard(d)

    if loop:
        loop.add_callback(_deliver)


def _parse_date_param(raw: Optional[str]) -> Optional[date]:
    if not raw or not raw.strip():
        return None
    try:
        return datetime.strptime(raw.strip()[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


def _parse_iso_dt(raw: Optional[str]) -> Optional[datetime]:
    if not raw or not raw.strip():
        return None
    try:
        dt = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
        return dt.replace(tzinfo=None)
    except ValueError:
        return None


def _parse_category_filter(session: Session, raw: Optional[str]) -> Optional[Set[int]]:
    if not raw or not raw.strip():
        return None
    parts = [p.strip() for p in raw.split(",") if p.strip()]
    if not parts:
        return None
    ids: Set[int] = set()
    names: Set[str] = set()
    for p in parts:
        if p.isdigit():
            ids.add(int(p))
        else:
            names.add(p.lower())
    if names:
        rows = session.execute(select(Category)).scalars().all()
        for c in rows:
            cname = c.name.lower()
            if cname in names or any(cname.startswith(n) for n in names):
                ids.add(c.id)
    return ids if ids else set()


def _serialize_category_brief(cat: Optional[Category]) -> Dict[str, Any]:
    if not cat:
        return {"id": None, "name": "", "color": "#4B5563", "icon": "pin"}
    return {
        "id": cat.id,
        "name": cat.name,
        "color": cat.color,
        "icon": cat.icon,
    }


def _serialize_news(
    item: News,
    matched_terms: Optional[List[str]] = None,
    window_views: Optional[int] = None,
) -> Dict[str, Any]:
    now = utcnow()
    is_new = bool(item.created_at and (now - item.created_at) <= timedelta(hours=24))
    pcat = item.primary_category
    tags = [
        _serialize_category_brief(tl.category)
        for tl in (item.tag_links or [])
        if tl.category is not None
    ]
    resolved_state = item.district.state if item.district else (item.state_name or "")
    resolved_district = item.district.name if item.district else (f"{resolved_state} (State-wide)" if resolved_state else "")
    scope_level = "district" if item.district_id is not None else ("state" if resolved_state else "unassigned")
    return {
        "id": item.id,
        "title": item.title,
        "summary": item.summary,
        "published_date": item.published_date.isoformat(),
        "primary_category_id": item.primary_category_id,
        "category_id": item.primary_category_id,
        "category_name": pcat.name if pcat else "",
        "category_color": pcat.color if pcat else "#4B5563",
        "category_icon": pcat.icon if pcat else "pin",
        "category_group": pcat.group.name if (pcat and pcat.group) else "",
        "tags": tags,
        "district_id": item.district_id,
        "district_name": resolved_district,
        "state": resolved_state,
        "scope_level": scope_level,
        "place_name": item.place_name or "",
        "latitude": item.latitude,
        "longitude": item.longitude,
        "location_accuracy": item.location_accuracy or "exact",
        "source_name": item.source_name,
        "article_url": item.article_url,
        "image_url": item.image_url,
        "view_count": item.view_count,
        "window_views": window_views if window_views is not None else item.view_count,
        "is_sample": bool(item.is_sample),
        "classification_confidence": round(float(item.classification_confidence or 1.0), 2),
        "needs_classification_review": float(item.classification_confidence or 1.0) < LOW_CONFIDENCE_THRESHOLD,
        "status": item.status,
        "is_new": is_new,
        "created_at": item.created_at.isoformat() + "Z" if item.created_at else None,
        "updated_at": item.updated_at.isoformat() + "Z" if item.updated_at else None,
        "matched_terms": matched_terms or [],
    }


def _serialize_pin(item: News) -> Dict[str, Any]:
    now = utcnow()
    pcat = item.primary_category
    resolved_state = item.district.state if item.district else (item.state_name or "")
    return {
        "id": item.id,
        "title": item.title,
        "district_id": item.district_id,
        "state": resolved_state,
        "scope_level": "district" if item.district_id is not None else ("state" if resolved_state else "unassigned"),
        "category_id": item.primary_category_id,
        "category_name": pcat.name if pcat else "",
        "category_color": pcat.color if pcat else "#4B5563",
        "category_icon": pcat.icon if pcat else "pin",
        "place_name": item.place_name or "",
        "latitude": item.latitude,
        "longitude": item.longitude,
        "location_accuracy": item.location_accuracy or "exact",
        "is_sample": bool(item.is_sample),
        "is_new": bool(item.created_at and (now - item.created_at) <= timedelta(hours=24)),
        "created_at": item.created_at.isoformat() + "Z" if item.created_at else None,
    }


def _fts_candidate_ids(session: Session, query: str) -> Optional[Set[int]]:
    tokens = [t for t in normalize_keyword(query).split() if t.isalnum() and len(t) >= 2]
    if not tokens:
        return None
    try:
        if IS_SQLITE:
            fts_expr = " AND ".join(f'"{t}"*' for t in tokens)
            rows = session.execute(
                text("SELECT rowid FROM news_fts WHERE news_fts MATCH :expr"),
                {"expr": fts_expr},
            ).scalars().all()
            return set(int(r) for r in rows)
        else:
            ts_query = " & ".join(f"{t}:*" for t in tokens)
            rows = session.execute(
                text(
                    "SELECT id FROM news WHERE to_tsvector('english', coalesce(title,'') || ' ' || coalesce(summary,'')) "
                    "@@ to_tsquery('english', :q)"
                ),
                {"q": ts_query},
            ).scalars().all()
            return set(int(r) for r in rows)
    except Exception:
        return None


def _matches_food_only(item: News, food_primary_ids: Set[int], food_ext_ids: Set[int]) -> bool:
    if item.primary_category_id in food_primary_ids:
        return True
    tag_ids = {tl.category_id for tl in (item.tag_links or [])}
    if tag_ids & food_primary_ids:
        return True
    if item.primary_category_id in food_ext_ids:
        return has_food_signal(f"{item.title} {item.summary}")
    return False


def _query_filtered_news(
    session: Session,
    *,
    district_id: Optional[int] = None,
    state_name: Optional[str] = None,
    category_ids: Optional[Set[int]] = None,
    primary_only: bool = False,
    food_only: bool = False,
    date_from: Optional[date] = None,
    date_to: Optional[date] = None,
    source_type: str = "all",
    q: str = "",
    district_search_only: bool = False,
    sort: str = "newest",
    created_after: Optional[datetime] = None,
) -> Tuple[List[Tuple[News, List[str], float]], Dict[int, int]]:
    """
    Query published news using indexed SQL filters + FTS index + secondary tags +
    Food-only toggle + typo-tolerant fuzzy search across title, summary, category,
    secondary tags, and place name.
    """
    min_date, max_date = get_rolling_5yr_window()
    needs_tags = bool(food_only or (q or "").strip() or (district_id is not None) or (state_name is not None))
    opts = [
        joinedload(News.primary_category).joinedload(Category.group),
        joinedload(News.district),
    ]
    if needs_tags:
        opts.append(selectinload(News.tag_links).joinedload(NewsTag.category))

    stmt = (
        select(News)
        .options(*opts)
        .where(News.status == "published")
    )

    if district_id is not None:
        # District strictly shows ONLY its own district news
        stmt = stmt.where(News.district_id == district_id)
    elif state_name:
        # State shows BOTH its own state-wide news (district_id IS NULL) AND all district news in that state
        st_low = state_name.strip().lower()
        state_dids = select(District.id).where(func.lower(District.state) == st_low)
        stmt = stmt.where(
            or_(
                News.district_id.in_(state_dids),
                func.lower(News.state_name) == st_low,
            )
        )

    if category_ids is not None:
        if len(category_ids) == 0:
            return [], {}
        if primary_only:
            stmt = stmt.where(News.primary_category_id.in_(category_ids))
        else:
            tagged_subq = select(NewsTag.news_id).where(NewsTag.category_id.in_(category_ids))
            stmt = stmt.where(
                or_(
                    News.primary_category_id.in_(category_ids),
                    News.id.in_(tagged_subq),
                )
            )

    if source_type == "real":
        stmt = stmt.where(News.is_sample.is_(False))
    elif source_type == "sample":
        stmt = stmt.where(News.is_sample.is_(True))

    effective_from = max(date_from, min_date) if date_from else min_date
    effective_to = min(date_to, max_date) if date_to else max_date
    stmt = stmt.where(News.published_date >= effective_from, News.published_date <= effective_to)

    if created_after is not None:
        stmt = stmt.where(News.created_at > created_after)

    food_primary_ids: Set[int] = set()
    food_ext_ids: Set[int] = set()
    if food_only:
        all_cats = session.execute(select(Category)).scalars().all()
        food_primary_ids = {c.id for c in all_cats if c.name in FOOD_PRIMARY_CATEGORIES}
        food_ext_ids = {c.id for c in all_cats if c.name in FOOD_EXTENDED_CATEGORIES}
        food_tag_subq = select(NewsTag.news_id).where(NewsTag.category_id.in_(food_primary_ids))
        stmt = stmt.where(
            or_(
                News.primary_category_id.in_(food_primary_ids | food_ext_ids),
                News.id.in_(food_tag_subq),
            )
        )

    q_clean = (q or "").strip()
    fts_ids: Optional[Set[int]] = _fts_candidate_ids(session, q_clean) if q_clean else None

    rows = session.execute(stmt).scalars().all()

    if food_only:
        rows = [r for r in rows if _matches_food_only(r, food_primary_ids, food_ext_ids)]

    matched: List[Tuple[News, List[str], float]] = []
    if q_clean:
        q_lower = q_clean.lower()

        def _item_fields(item: News) -> List[str]:
            tag_names = " ".join(
                tl.category.name for tl in (item.tag_links or []) if tl.category
            )
            base = [
                item.title,
                item.summary,
                item.primary_category.name if item.primary_category else "",
                tag_names,
                item.place_name or "",
            ]
            if not district_search_only:
                base.extend([
                    item.district.name if item.district else "",
                    item.district.state if item.district else "",
                    item.source_name,
                ])
            return base

        for item in rows:
            if fts_ids and not district_search_only and item.id not in fts_ids:
                tag_str = " ".join(
                    tl.category.name.lower() for tl in (item.tag_links or []) if tl.category
                )
                if (
                    q_lower not in (item.place_name or "").lower()
                    and q_lower not in (item.district.name.lower() if item.district else "")
                    and q_lower not in (item.district.state.lower() if item.district else "")
                    and q_lower not in (item.primary_category.name.lower() if item.primary_category else "")
                    and q_lower not in tag_str
                ):
                    continue
            ok, score, terms = match_fields_fuzzy(q_clean, _item_fields(item))
            if ok:
                matched.append((item, terms, score))

        if not matched and fts_ids:
            for item in rows:
                ok, score, terms = match_fields_fuzzy(q_clean, _item_fields(item))
                if ok:
                    matched.append((item, terms, score))
    else:
        matched = [(item, [], 0.0) for item in rows]

    recent_views: Dict[int, int] = {}
    if sort == "trending" and matched:
        since = utcnow() - timedelta(days=7)
        news_ids = [m[0].id for m in matched]
        vc_rows = session.execute(
            select(View.news_id, func.count(View.id))
            .where(View.news_id.in_(news_ids), View.viewed_at >= since)
            .group_by(View.news_id)
        ).all()
        recent_views = {nid: int(cnt) for nid, cnt in vc_rows}

    if sort == "oldest":
        matched.sort(key=lambda t: (t[0].published_date, t[0].id))
    elif sort == "trending":
        matched.sort(
            key=lambda t: (
                recent_views.get(t[0].id, 0),
                t[0].view_count,
                t[0].published_date,
                t[0].id,
            ),
            reverse=True,
        )
    else:
        matched.sort(key=lambda t: (t[0].published_date, t[0].created_at, t[0].id), reverse=True)

    return matched, recent_views


def _get_import_status_payload(session: Session, include_coverage: bool = False) -> Dict[str, Any]:
    now = utcnow()
    recent_logs = session.execute(
        select(ImportLog).order_by(ImportLog.started_at.desc()).limit(30)
    ).scalars().all()

    last_success = session.execute(
        select(ImportLog)
        .where(ImportLog.error_message.is_(None), ImportLog.finished_at.is_not(None))
        .order_by(ImportLog.finished_at.desc())
        .limit(1)
    ).scalar_one_or_none()

    last_success_at = last_success.finished_at if last_success else None

    one_hour_ago = now - timedelta(hours=1)
    recent_errors = [l for l in recent_logs if l.error_message]
    updates_delayed = False
    if recent_errors:
        if last_success_at is None:
            oldest_err = min(l.started_at for l in recent_errors)
            updates_delayed = oldest_err <= one_hour_ago
        elif last_success_at < one_hour_ago and any(l.started_at > last_success_at for l in recent_errors):
            updates_delayed = True

    needs_location_count = session.execute(
        select(func.count(News.id)).where(News.status == "needs_location")
    ).scalar_one()

    rejected_count = session.execute(
        select(func.count(News.id)).where(News.status == "rejected")
    ).scalar_one()

    low_confidence_count = session.execute(
        select(func.count(News.id)).where(
            News.status == "published",
            News.classification_confidence < LOW_CONFIDENCE_THRESHOLD,
        )
    ).scalar_one()

    payload: Dict[str, Any] = {
        "last_success_at": last_success_at.isoformat() + "Z" if last_success_at else None,
        "updates_delayed": updates_delayed,
        "interval_minutes": LIVE_IMPORT_INTERVAL_MINUTES,
        "needs_location_count": int(needs_location_count),
        "rejected_count": int(rejected_count),
        "low_confidence_count": int(low_confidence_count),
        "server_time": now.isoformat() + "Z",
        "recent_logs": [
            {
                "id": l.id,
                "started_at": l.started_at.isoformat() + "Z" if l.started_at else None,
                "finished_at": l.finished_at.isoformat() + "Z" if l.finished_at else None,
                "source": l.source,
                "fetched_count": l.fetched_count,
                "added_count": l.added_count,
                "skipped_count": l.skipped_count,
                "needs_location_count": l.needs_location_count,
                "error_message": l.error_message,
            }
            for l in recent_logs
        ],
    }

    if include_coverage:
        rows = session.execute(
            select(News)
            .options(
                joinedload(News.primary_category).joinedload(Category.group),
                joinedload(News.district),
            )
            .where(News.status == "published")
        ).scalars().unique().all()

        by_cat = Counter(r.primary_category.name for r in rows if r.primary_category)
        by_group = Counter(
            r.primary_category.group.name
            for r in rows
            if r.primary_category and r.primary_category.group
        )
        by_state = Counter(
            (r.district.state if r.district else r.state_name)
            for r in rows
            if (r.district or r.state_name)
        )
        by_district = Counter(r.district_id for r in rows if r.district_id)
        by_year = Counter(str(r.published_date.year) for r in rows)
        by_acc = Counter(r.location_accuracy or "exact" for r in rows)
        food_districts = {
            r.district_id
            for r in rows
            if r.district_id and r.primary_category and r.primary_category.name in FOOD_PRIMARY_CATEGORIES
        }
        real_count = sum(1 for r in rows if not r.is_sample)
        sample_count = sum(1 for r in rows if r.is_sample)
        min_d, max_d = get_rolling_5yr_window()
        group_bc_total = by_group.get("Food and lifestyle", 0) + by_group.get("Entertainment and features", 0)

        payload["coverage"] = {
            "total_published": len(rows),
            "real_count": real_count,
            "sample_count": sample_count,
            "states_covered": len(by_state),
            "min_per_state": min(by_state.values()) if by_state else 0,
            "min_per_category": min(by_cat.values()) if by_cat else 0,
            "districts_5plus": sum(1 for c in by_district.values() if c >= 5),
            "active_districts": len(by_district),
            "food_districts_count": len(food_districts),
            "group_bc_total": group_bc_total,
            "by_group": dict(sorted(by_group.items())),
            "by_category": dict(sorted(by_cat.items())),
            "by_state": dict(sorted(by_state.items())),
            "by_year": dict(sorted(by_year.items())),
            "by_accuracy": dict(by_acc),
            "rolling_window": {"min": min_d.isoformat(), "max": max_d.isoformat()},
        }
    return payload


class BaseAPIHandler(tornado.web.RequestHandler):
    def set_default_headers(self):
        self.set_header("Content-Type", "application/json; charset=utf-8")
        self.set_header("Cache-Control", "no-store")

    def write_json(self, payload: Any, status_code: int = 200):
        self.set_status(status_code)
        self.finish(json.dumps(payload, ensure_ascii=False))

    def read_json_body(self) -> Dict[str, Any]:
        if not self.request.body:
            return {}
        try:
            return json.loads(self.request.body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValidationError("Request body must be valid JSON.") from exc

    def parse_common_filter_args(self, session: Session) -> Dict[str, Any]:
        return {
            "category_ids": _parse_category_filter(session, self.get_query_argument("categories", "")),
            "primary_only": self.get_query_argument("primary_only", "0") == "1",
            "food_only": self.get_query_argument("food_only", "0") == "1",
            "date_from": _parse_date_param(self.get_query_argument("date_from", "")),
            "date_to": _parse_date_param(self.get_query_argument("date_to", "")),
            "source_type": self.get_query_argument("source_type", "all").lower(),
            "q": self.get_query_argument("q", ""),
            "sort": self.get_query_argument("sort", "newest").lower(),
        }

    def _set_user_cookie(self, user_id: int) -> None:
        self.set_secure_cookie(
            "user_session",
            str(user_id),
            expires_days=7,
            httponly=True,
            samesite="Lax",
        )

    def _set_admin_cookie(self) -> None:
        self.set_secure_cookie(
            "admin_session",
            "authenticated",
            expires_days=7,
            httponly=True,
            samesite="Lax",
        )

    def get_current_user(self) -> Optional[Dict[str, Any]]:
        uid_raw = self.get_secure_cookie("user_session", max_age_days=7)
        if uid_raw:
            uid_str = uid_raw.decode("utf-8", errors="ignore").strip()
            if uid_str.isdigit():
                with get_session() as session:
                    user = session.get(User, int(uid_str))
                    if user:
                        return serialize_user(user)
        # Fallback: if admin_session cookie is set directly, surface Demo Admin profile
        admin_raw = self.get_secure_cookie("admin_session", max_age_days=7)
        if admin_raw and admin_raw.decode("utf-8", errors="ignore") == "authenticated":
            with get_session() as session:
                admin_u = session.execute(
                    select(User).where(User.email == DEMO_ADMIN_EMAIL)
                ).scalar_one_or_none()
                if admin_u:
                    return serialize_user(admin_u)
            return {
                "id": 0,
                "full_name": DEMO_ADMIN_NAME,
                "email": DEMO_ADMIN_EMAIL,
                "role": "admin",
                "is_demo": True,
            }
        return None

    def is_admin_authed(self) -> bool:
        if not ADMIN_PASSWORD:
            return True
        cookie_val = self.get_secure_cookie("admin_session", max_age_days=7)
        if cookie_val and cookie_val.decode("utf-8", errors="ignore") == "authenticated":
            return True
        hdr_pw = self.request.headers.get("X-Admin-Password", "")
        if hdr_pw and hmac.compare_digest(hdr_pw, ADMIN_PASSWORD):
            return True
        return False

    def require_admin(self) -> bool:
        if self.is_admin_authed():
            return True
        self.write_json({"error": "Admin login required.", "auth_required": True}, status_code=401)
        return False


class AuthMeHandler(BaseAPIHandler):
    def get(self):
        user = self.get_current_user()
        self.write_json({
            "authenticated": user is not None,
            "user": user,
            "is_admin": self.is_admin_authed(),
        })


class AuthSignupHandler(BaseAPIHandler):
    def post(self):
        try:
            body = self.read_json_body()
        except ValidationError as exc:
            self.write_json({"error": exc.message}, status_code=400)
            return

        full_name = str(body.get("full_name") or "").strip()
        email = normalize_email(str(body.get("email") or ""))
        password = str(body.get("password") or "")

        if len(full_name) < 2 or len(full_name) > 120:
            self.write_json({"error": "Please enter your full name (2–120 characters)."}, status_code=400)
            return
        if not is_valid_email(email):
            self.write_json({"error": "Please enter a valid email address."}, status_code=400)
            return
        if len(password) < 6:
            self.write_json({"error": "Password must be at least 6 characters long."}, status_code=400)
            return

        with get_session() as session:
            existing = session.execute(select(User).where(User.email == email)).scalar_one_or_none()
            if existing:
                self.write_json({"error": "An account with this email already exists. Please sign in."}, status_code=409)
                return
            user = User(
                full_name=full_name,
                email=email,
                password_hash=hash_password(password),
                role="user",
                is_demo=False,
            )
            session.add(user)
            session.flush()
            user_data = serialize_user(user)

        self._set_user_cookie(user_data["id"])
        self.clear_cookie("admin_session")
        self.write_json(
            {"authenticated": True, "user": user_data, "redirect": "/"},
            status_code=201,
        )


class AuthLoginHandler(BaseAPIHandler):
    def post(self):
        try:
            body = self.read_json_body()
        except ValidationError as exc:
            self.write_json({"error": exc.message}, status_code=400)
            return

        email = normalize_email(str(body.get("email") or ""))
        password = str(body.get("password") or "")
        if not email or not password:
            self.write_json({"error": "Email and password are required."}, status_code=400)
            return

        user = authenticate_user(email, password)
        if not user:
            self.write_json({"error": "Invalid email or password."}, status_code=401)
            return

        self._set_user_cookie(user.id)
        if user.role == "admin":
            self._set_admin_cookie()
            redirect_to = "/admin"
        else:
            self.clear_cookie("admin_session")
            redirect_to = "/"

        self.write_json({
            "authenticated": True,
            "user": serialize_user(user),
            "is_admin": user.role == "admin",
            "redirect": redirect_to,
        })


class AuthLogoutHandler(BaseAPIHandler):
    def post(self):
        self.clear_cookie("user_session")
        self.clear_cookie("admin_session")
        self.write_json({"authenticated": False, "redirect": "/login"})


class AuthForgotPasswordHandler(BaseAPIHandler):
    """Generate a single-use 15-minute 6-digit reset code for a registered user account."""

    def post(self):
        try:
            body = self.read_json_body()
        except ValidationError as exc:
            self.write_json({"error": exc.message}, status_code=400)
            return

        email = normalize_email(str(body.get("email") or ""))
        if not is_valid_email(email):
            self.write_json({"error": "Please enter a valid email address."}, status_code=400)
            return

        with get_session() as session:
            user = session.execute(select(User).where(User.email == email)).scalar_one_or_none()
            if not user:
                self.write_json(
                    {"error": "No account found with that email address. Try signing up first."},
                    status_code=404,
                )
                return
            if user.role == "admin":
                self.write_json(
                    {"error": "Admin passwords are managed by the platform owner (ADMIN_PASSWORD)."},
                    status_code=403,
                )
                return

            # Invalidate any prior unused reset codes for this user
            prior_tokens = session.execute(
                select(PasswordResetToken).where(
                    PasswordResetToken.user_id == user.id,
                    PasswordResetToken.used.is_(False),
                )
            ).scalars().all()
            for t in prior_tokens:
                t.used = True

            code = f"{secrets.randbelow(900000) + 100000}"
            now = utcnow()
            session.add(PasswordResetToken(
                user_id=user.id,
                code=code,
                expires_at=now + timedelta(minutes=15),
                used=False,
                created_at=now,
            ))

        self.write_json({
            "ok": True,
            "email": email,
            "expires_minutes": 15,
            "demo_reset_code": code,
            "message": "Verification code generated (valid for 15 minutes). Enter the code below to set a new password.",
        })


class AuthResetPasswordHandler(BaseAPIHandler):
    """Verify a 6-digit reset code and update the user's password."""

    def post(self):
        try:
            body = self.read_json_body()
        except ValidationError as exc:
            self.write_json({"error": exc.message}, status_code=400)
            return

        email = normalize_email(str(body.get("email") or ""))
        code = str(body.get("code") or "").strip()
        new_password = str(body.get("new_password") or "")

        if not is_valid_email(email):
            self.write_json({"error": "Please enter a valid email address."}, status_code=400)
            return
        if not code or len(code) != 6 or not code.isdigit():
            self.write_json({"error": "Please enter the 6-digit verification code."}, status_code=400)
            return
        if len(new_password) < 6:
            self.write_json({"error": "New password must be at least 6 characters long."}, status_code=400)
            return

        now = utcnow()
        with get_session() as session:
            user = session.execute(select(User).where(User.email == email)).scalar_one_or_none()
            if not user or user.role == "admin":
                self.write_json({"error": "Invalid reset request."}, status_code=400)
                return

            token = session.execute(
                select(PasswordResetToken)
                .where(
                    PasswordResetToken.user_id == user.id,
                    PasswordResetToken.used.is_(False),
                )
                .order_by(PasswordResetToken.id.desc())
            ).scalars().first()

            if not token or token.expires_at < now or not hmac.compare_digest(token.code, code):
                self.write_json(
                    {"error": "Invalid or expired verification code. Please request a new code."},
                    status_code=400,
                )
                return

            user.password_hash = hash_password(new_password)
            token.used = True

        self.write_json({
            "ok": True,
            "message": "Your password has been updated! You can now sign in with your new password.",
        })


class AdminAuthStatusHandler(BaseAPIHandler):
    def get(self):
        self.write_json({
            "authenticated": self.is_admin_authed(),
            "password_protected": bool(ADMIN_PASSWORD),
            "user": self.get_current_user(),
        })


class AdminLoginHandler(BaseAPIHandler):
    def post(self):
        try:
            body = self.read_json_body()
        except ValidationError as exc:
            self.write_json({"error": exc.message}, status_code=400)
            return
        email = normalize_email(str(body.get("email") or ""))
        password = str(body.get("password") or "")

        admin_user = None
        if email:
            admin_user = authenticate_user(email, password, required_role="admin")
        elif ADMIN_PASSWORD and hmac.compare_digest(password, ADMIN_PASSWORD):
            with get_session() as session:
                admin_user = session.execute(
                    select(User).where(User.email == DEMO_ADMIN_EMAIL)
                ).scalar_one_or_none()
                if admin_user:
                    session.expunge(admin_user)

        if admin_user or (not email and ADMIN_PASSWORD and hmac.compare_digest(password, ADMIN_PASSWORD)):
            self._set_admin_cookie()
            if admin_user:
                self._set_user_cookie(admin_user.id)
            self.write_json({
                "authenticated": True,
                "is_admin": True,
                "user": serialize_user(admin_user) if admin_user else {
                    "id": 0,
                    "full_name": DEMO_ADMIN_NAME,
                    "email": DEMO_ADMIN_EMAIL,
                    "role": "admin",
                    "is_demo": True,
                },
                "redirect": "/admin",
            })
        else:
            self.write_json({"error": "Invalid admin credentials."}, status_code=401)


class AdminLogoutHandler(BaseAPIHandler):
    def post(self):
        self.clear_cookie("admin_session")
        self.clear_cookie("user_session")
        self.write_json({"authenticated": False, "redirect": "/login"})


class LoginPageHandler(tornado.web.RequestHandler):
    def get(self):
        force_mode = self.get_query_argument("mode", "").strip().lower()
        switch_flag = self.get_query_argument("switch", "0") == "1"
        has_user = bool(self.get_secure_cookie("user_session", max_age_days=7))
        has_admin = (
            self.get_secure_cookie("admin_session", max_age_days=7) or b""
        ).decode("utf-8", errors="ignore") == "authenticated"
        if not switch_flag and force_mode != "admin" and (has_user or has_admin):
            next_url = self.get_query_argument("next", "")
            if next_url == "/admin" and has_admin:
                self.redirect("/admin")
                return
            self.redirect("/")
            return
        login_path = STATIC_DIR / "login.html"
        self.set_header("Content-Type", "text/html; charset=utf-8")
        self.set_header("Cache-Control", "no-cache")
        self.finish(login_path.read_text(encoding="utf-8"))


class IndexHandler(tornado.web.RequestHandler):
    def get(self):
        uid_raw = self.get_secure_cookie("user_session", max_age_days=7)
        admin_raw = self.get_secure_cookie("admin_session", max_age_days=7)
        is_authed = False
        if admin_raw and admin_raw.decode("utf-8", errors="ignore") == "authenticated":
            is_authed = True
        elif uid_raw:
            uid_str = uid_raw.decode("utf-8", errors="ignore").strip()
            if uid_str.isdigit():
                with get_session() as session:
                    is_authed = session.get(User, int(uid_str)) is not None
        if not is_authed:
            self.redirect("/login")
            return
        index_path = STATIC_DIR / "index.html"
        self.set_header("Content-Type", "text/html; charset=utf-8")
        self.set_header("Cache-Control", "no-cache")
        self.finish(index_path.read_text(encoding="utf-8"))


class AdminPageHandler(tornado.web.RequestHandler):
    def get(self):
        admin_path = STATIC_DIR / "admin.html"
        self.set_header("Content-Type", "text/html; charset=utf-8")
        self.set_header("Cache-Control", "no-cache")
        self.finish(admin_path.read_text(encoding="utf-8"))


class GeoJSONHandler(tornado.web.RequestHandler):
    _cached_bytes: Optional[bytes] = None

    def get(self):
        if GeoJSONHandler._cached_bytes is None:
            GeoJSONHandler._cached_bytes = GEOJSON_PATH.read_bytes()
        self.set_header("Content-Type", "application/geo+json; charset=utf-8")
        self.set_header("Cache-Control", "public, max-age=86400")
        self.finish(GeoJSONHandler._cached_bytes)


class StatesGeoJSONHandler(tornado.web.RequestHandler):
    _cached_bytes: Optional[bytes] = None

    def get(self):
        if StatesGeoJSONHandler._cached_bytes is None:
            StatesGeoJSONHandler._cached_bytes = STATES_GEOJSON_PATH.read_bytes()
        self.set_header("Content-Type", "application/geo+json; charset=utf-8")
        self.set_header("Cache-Control", "public, max-age=86400")
        self.finish(StatesGeoJSONHandler._cached_bytes)


class LiveStreamHandler(tornado.web.RequestHandler):
    """Server-Sent Events (SSE) stream for instant live news notifications."""

    async def get(self):
        self.set_header("Content-Type", "text/event-stream")
        self.set_header("Cache-Control", "no-cache")
        self.set_header("Connection", "keep-alive")
        self.set_header("X-Accel-Buffering", "no")

        _SSE_CLIENTS.add(self)
        self.write(f"event: connected\ndata: {json.dumps({'server_time': utcnow().isoformat() + 'Z'})}\n\n")
        await self.flush()

        try:
            while not self.request.connection.stream.closed():
                await asyncio.sleep(25)
                self.write(": keepalive\n\n")
                await self.flush()
        except Exception:
            pass
        finally:
            _SSE_CLIENTS.discard(self)

    def on_connection_close(self):
        _SSE_CLIENTS.discard(self)


class CategoriesHandler(BaseAPIHandler):
    def get(self):
        min_d, max_d = get_rolling_5yr_window()
        with get_session() as session:
            groups = session.execute(
                select(CategoryGroup).order_by(CategoryGroup.sort_order, CategoryGroup.id)
            ).scalars().all()
            cats = session.execute(
                select(Category)
                .options(joinedload(Category.group))
                .order_by(Category.id)
            ).scalars().all()

            primary_counts = dict(
                session.execute(
                    select(News.primary_category_id, func.count(News.id))
                    .where(News.status == "published")
                    .group_by(News.primary_category_id)
                ).all()
            )

            self.write_json({
                "groups": [
                    {"id": g.id, "name": g.name, "sort_order": g.sort_order}
                    for g in groups
                ],
                "categories": [
                    {
                        "id": c.id,
                        "name": c.name,
                        "group_id": c.group_id,
                        "group_name": c.group.name if c.group else "",
                        "color": c.color,
                        "icon": c.icon,
                        "description": c.description,
                        "count": int(primary_counts.get(c.id, 0)),
                    }
                    for c in cats
                ],
                "date_bounds": {
                    "min": min_d.isoformat(),
                    "max": max_d.isoformat(),
                },
            })


class CategoryCountsHandler(BaseAPIHandler):
    """Category and category-group counts respecting active filters."""

    def get(self):
        district_id_raw = self.get_query_argument("district_id", "")
        district_id = int(district_id_raw) if district_id_raw.isdigit() else None

        with get_session() as session:
            args = self.parse_common_filter_args(session)
            matched, _ = _query_filtered_news(
                session,
                district_id=district_id,
                category_ids=None,  # Show counts across all categories for the active non-cat filters
                food_only=args["food_only"],
                date_from=args["date_from"],
                date_to=args["date_to"],
                source_type=args["source_type"],
                q=args["q"],
            )
            cats = session.execute(
                select(Category).options(joinedload(Category.group)).order_by(Category.id)
            ).scalars().all()

            primary_cnt: Counter = Counter()
            any_tag_cnt: Counter = Counter()
            group_cnt: Counter = Counter()

            for item, _, _ in matched:
                primary_cnt[item.primary_category_id] += 1
                any_tag_cnt[item.primary_category_id] += 1
                if item.primary_category and item.primary_category.group:
                    group_cnt[item.primary_category.group.name] += 1
                for tl in (item.tag_links or []):
                    if tl.category_id != item.primary_category_id:
                        any_tag_cnt[tl.category_id] += 1

            self.write_json({
                "total": len(matched),
                "by_category": [
                    {
                        "id": c.id,
                        "name": c.name,
                        "group_name": c.group.name if c.group else "",
                        "color": c.color,
                        "icon": c.icon,
                        "primary_count": int(primary_cnt.get(c.id, 0)),
                        "total_with_tags": int(any_tag_cnt.get(c.id, 0)),
                    }
                    for c in cats
                ],
                "by_group": dict(group_cnt),
            })


class DistrictsHandler(BaseAPIHandler):
    def get(self):
        state_filter = self.get_query_argument("state", "").strip() or None
        with get_session() as session:
            args = self.parse_common_filter_args(session)
            matched, _ = _query_filtered_news(
                session,
                state_name=state_filter,
                category_ids=args["category_ids"],
                primary_only=args["primary_only"],
                food_only=args["food_only"],
                date_from=args["date_from"],
                date_to=args["date_to"],
                source_type=args["source_type"],
                q=args["q"],
            )

            counts_by_district: Dict[int, int] = {}
            cat_counts_by_district: Dict[int, Counter] = {}
            cat_meta: Dict[int, Category] = {}

            for item, _, _ in matched:
                did = item.district_id
                if did is None:
                    continue
                counts_by_district[did] = counts_by_district.get(did, 0) + 1
                cat_counts_by_district.setdefault(did, Counter())[item.primary_category_id] += 1
                if item.primary_category:
                    cat_meta[item.primary_category_id] = item.primary_category

            districts = session.execute(
                select(District).order_by(District.state, District.name)
            ).scalars().all()
            weather_map = get_batch_weather(session, force_refresh_stale=False)

            payload = []
            for d in districts:
                top_cat_payload = None
                if d.id in cat_counts_by_district and cat_counts_by_district[d.id]:
                    top_cid, top_cnt = cat_counts_by_district[d.id].most_common(1)[0]
                    cm = cat_meta.get(top_cid)
                    if cm:
                        top_cat_payload = {
                            "id": cm.id,
                            "name": cm.name,
                            "color": cm.color,
                            "icon": cm.icon,
                            "count": int(top_cnt),
                        }
                payload.append({
                    "id": d.id,
                    "name": d.name,
                    "state": d.state,
                    "latitude": d.latitude,
                    "longitude": d.longitude,
                    "boundary_ref": d.boundary_ref,
                    "news_count": counts_by_district.get(d.id, 0),
                    "top_category": top_cat_payload,
                    "weather": weather_map.get(d.id),
                })

            self.write_json({
                "districts": payload,
                "total_matching_news": len(matched),
            })


class StatesHandler(BaseAPIHandler):
    """State (Negeri) level aggregated stats, top category, weather & district lists."""

    def get(self):
        state_filter = self.get_query_argument("state", "").strip() or None
        with get_session() as session:
            args = self.parse_common_filter_args(session)
            matched, _ = _query_filtered_news(
                session,
                state_name=state_filter,
                category_ids=args["category_ids"],
                primary_only=args["primary_only"],
                food_only=args["food_only"],
                date_from=args["date_from"],
                date_to=args["date_to"],
                source_type=args["source_type"],
                q=args["q"],
            )

            counts_by_district: Dict[int, int] = {}
            counts_by_state: Dict[str, int] = {}
            statewide_by_state: Dict[str, int] = {}
            cat_counts_by_state: Dict[str, Counter] = {}
            cat_meta: Dict[int, Category] = {}

            for item, _, _ in matched:
                st_name = item.district.state if item.district else (item.state_name or "")
                if not st_name:
                    continue
                if item.district_id is not None:
                    counts_by_district[item.district_id] = counts_by_district.get(item.district_id, 0) + 1
                else:
                    statewide_by_state[st_name] = statewide_by_state.get(st_name, 0) + 1
                counts_by_state[st_name] = counts_by_state.get(st_name, 0) + 1
                cat_counts_by_state.setdefault(st_name, Counter())[item.primary_category_id] += 1
                if item.primary_category:
                    cat_meta[item.primary_category_id] = item.primary_category

            districts = session.execute(
                select(District).order_by(District.state, District.name)
            ).scalars().all()
            weather_map = get_batch_weather(session, force_refresh_stale=False)

            by_state: Dict[str, List[District]] = {}
            for d in districts:
                by_state.setdefault(d.state, []).append(d)

            payload = []
            for st_name in sorted(by_state.keys()):
                st_districts = by_state[st_name]
                # Choose representative district (highest news count or first with cached weather)
                rep = max(
                    st_districts,
                    key=lambda d: (
                        counts_by_district.get(d.id, 0),
                        1 if (weather_map.get(d.id) and not weather_map[d.id].get("unavailable")) else 0,
                    ),
                )
                avg_lat = sum(d.latitude for d in st_districts) / len(st_districts)
                avg_lon = sum(d.longitude for d in st_districts) / len(st_districts)

                top_cat_payload = None
                if st_name in cat_counts_by_state and cat_counts_by_state[st_name]:
                    top_cid, top_cnt = cat_counts_by_state[st_name].most_common(1)[0]
                    cm = cat_meta.get(top_cid)
                    if cm:
                        top_cat_payload = {
                            "id": cm.id,
                            "name": cm.name,
                            "color": cm.color,
                            "icon": cm.icon,
                            "count": int(top_cnt),
                        }

                # Find any available weather among state's districts (prefer representative)
                st_weather = weather_map.get(rep.id)
                if not st_weather or st_weather.get("unavailable"):
                    for d in st_districts:
                        cand_w = weather_map.get(d.id)
                        if cand_w and not cand_w.get("unavailable"):
                            st_weather = cand_w
                            break

                dist_list = sorted(
                    [
                        {
                            "id": d.id,
                            "name": d.name,
                            "news_count": counts_by_district.get(d.id, 0),
                        }
                        for d in st_districts
                    ],
                    key=lambda x: (-x["news_count"], x["name"]),
                )

                payload.append({
                    "state": st_name,
                    "district_count": len(st_districts),
                    "active_district_count": sum(1 for d in st_districts if counts_by_district.get(d.id, 0) > 0),
                    "news_count": counts_by_state.get(st_name, 0),
                    "statewide_count": statewide_by_state.get(st_name, 0),
                    "top_category": top_cat_payload,
                    "latitude": round(avg_lat, 5),
                    "longitude": round(avg_lon, 5),
                    "representative_district_id": rep.id,
                    "representative_district_name": rep.name,
                    "weather": st_weather,
                    "districts": dist_list,
                })

            self.write_json({
                "states": payload,
                "total_matching_news": len(matched),
            })


class MapPinsHandler(BaseAPIHandler):
    def get(self):
        district_id_raw = self.get_query_argument("district_id", "")
        district_id = int(district_id_raw) if district_id_raw.isdigit() else None
        state_filter = self.get_query_argument("state", "").strip() or None
        district_search = self.get_query_argument("district_search", "0") == "1"

        with get_session() as session:
            args = self.parse_common_filter_args(session)
            matched, _ = _query_filtered_news(
                session,
                district_id=district_id,
                state_name=state_filter if district_id is None else None,
                category_ids=args["category_ids"],
                primary_only=args["primary_only"],
                food_only=args["food_only"],
                date_from=args["date_from"],
                date_to=args["date_to"],
                source_type=args["source_type"],
                q=args["q"],
                district_search_only=district_search,
                sort="newest",
            )
            pins = [
                _serialize_pin(item)
                for item, _, _ in matched
                if item.latitude is not None and item.longitude is not None
            ]
            self.write_json({
                "pins": pins,
                "total": len(pins),
                "server_time": utcnow().isoformat() + "Z",
            })


class NewsImagesHandler(BaseAPIHandler):
    """Return distinct real news article image URLs for the login backdrop photo mosaic."""

    _cache_ts: float = 0.0
    _cache_urls: List[str] = []

    def get(self):
        now_ts = time.monotonic()
        if not NewsImagesHandler._cache_urls or (now_ts - NewsImagesHandler._cache_ts) > 300:
            with get_session() as session:
                rows = session.execute(
                    select(News.image_url)
                    .where(
                        News.status == "published",
                        News.image_url.is_not(None),
                        News.image_url != "",
                    )
                    .order_by(News.published_date.desc(), News.id.desc())
                ).scalars().all()
            seen: Set[str] = set()
            uniq: List[str] = []
            for u in rows:
                u_clean = (u or "").strip()
                if u_clean.startswith(("http://", "https://")) and u_clean not in seen:
                    seen.add(u_clean)
                    uniq.append(u_clean)
            NewsImagesHandler._cache_urls = uniq
            NewsImagesHandler._cache_ts = now_ts

        self.set_header("Cache-Control", "public, max-age=300")
        self.write_json({
            "total": len(NewsImagesHandler._cache_urls),
            "images": NewsImagesHandler._cache_urls,
        })


class NewsListHandler(BaseAPIHandler):
    def get(self):
        district_id_raw = self.get_query_argument("district_id", "")
        district_id = int(district_id_raw) if district_id_raw.isdigit() else None
        state_filter = self.get_query_argument("state", "").strip() or None
        scope_mode = self.get_query_argument("district_search", "0") == "1"

        try:
            limit = min(200, max(1, int(self.get_query_argument("limit", "30"))))
            offset = max(0, int(self.get_query_argument("offset", "0")))
        except ValueError:
            limit, offset = 30, 0

        with get_session() as session:
            args = self.parse_common_filter_args(session)
            matched, recent_views = _query_filtered_news(
                session,
                district_id=district_id,
                state_name=state_filter if district_id is None else None,
                category_ids=args["category_ids"],
                primary_only=args["primary_only"],
                food_only=args["food_only"],
                date_from=args["date_from"],
                date_to=args["date_to"],
                source_type=args["source_type"],
                q=args["q"],
                district_search_only=scope_mode,
                sort=args["sort"],
            )
            page = matched[offset : offset + limit]
            self.write_json({
                "items": [
                    _serialize_news(item, terms, recent_views.get(item.id))
                    for item, terms, _ in page
                ],
                "total": len(matched),
                "limit": limit,
                "offset": offset,
                "has_more": (offset + len(page)) < len(matched),
                "query": args["q"].strip(),
            })

    def post(self):
        try:
            data = self.read_json_body()
            allow_nl = bool(data.get("allow_needs_location", False))
            with get_session() as session:
                news = validate_and_build_news(session, data, allow_needs_location=allow_nl)
                session.add(news)
                session.flush()
                loaded = session.execute(
                    select(News)
                    .options(
                        joinedload(News.primary_category).joinedload(Category.group),
                        joinedload(News.district),
                        joinedload(News.tag_links).joinedload(NewsTag.category),
                    )
                    .where(News.id == news.id)
                ).unique().scalar_one()
                serialized = _serialize_news(loaded)

            if serialized["status"] == "published":
                broadcast_live_update({
                    "count": 1,
                    "ids": [serialized["id"]],
                    "server_time": utcnow().isoformat() + "Z",
                })
            self.write_json({"item": serialized}, status_code=201)
        except ValidationError as exc:
            self.write_json({"error": exc.message}, status_code=exc.status_code)
        except IntegrityError:
            self.write_json(
                {"error": "Duplicate article_url: this article already exists."},
                status_code=409,
            )


class NewsSinceHandler(BaseAPIHandler):
    def get(self):
        since_dt = _parse_iso_dt(self.get_query_argument("since", ""))
        if since_dt is None:
            since_dt = utcnow() - timedelta(minutes=15)

        district_id_raw = self.get_query_argument("district_id", "")
        district_id = int(district_id_raw) if district_id_raw.isdigit() else None
        state_param = self.get_query_argument("state", "").strip() or None

        with get_session() as session:
            total_new_all = session.execute(
                select(func.count(News.id)).where(
                    News.status == "published",
                    News.created_at > since_dt,
                )
            ).scalar_one()

            args = self.parse_common_filter_args(session)
            matched, _ = _query_filtered_news(
                session,
                district_id=district_id,
                state_name=state_param if district_id is None else None,
                category_ids=args["category_ids"],
                primary_only=args["primary_only"],
                food_only=args["food_only"],
                date_from=args["date_from"],
                date_to=args["date_to"],
                source_type=args["source_type"],
                q=args["q"],
                sort="newest",
                created_after=since_dt,
            )

            matching_items = [_serialize_news(item, terms) for item, terms, _ in matched]
            hidden_count = max(0, int(total_new_all) - len(matching_items))
            import_status = _get_import_status_payload(session, include_coverage=False)

            self.write_json({
                "since": since_dt.isoformat() + "Z",
                "server_time": utcnow().isoformat() + "Z",
                "total_new": int(total_new_all),
                "matching_count": len(matching_items),
                "hidden_by_filters_count": hidden_count,
                "items": matching_items,
                "import_status": import_status,
            })


class NewsImportHandler(BaseAPIHandler):
    def post(self):
        content_type = (self.request.headers.get("Content-Type") or "").lower()
        records: List[Dict[str, Any]] = []
        try:
            if "csv" in content_type or "text/plain" in content_type:
                text_body = self.request.body.decode("utf-8-sig")
                reader = csv.DictReader(io.StringIO(text_body))
                records = list(reader)
            else:
                body = self.read_json_body()
                if isinstance(body, list):
                    records = body
                elif isinstance(body, dict) and isinstance(body.get("items"), list):
                    records = body["items"]
                else:
                    raise ValidationError("Provide a JSON array or {\"items\": [...]} payload.")
        except ValidationError as exc:
            self.write_json({"error": exc.message}, status_code=exc.status_code)
            return

        inserted = 0
        needs_loc = 0
        rejected: List[Dict[str, Any]] = []
        seen_urls: Set[str] = set()
        published_ids: List[int] = []
        started = utcnow()

        with get_session() as session:
            for idx, rec in enumerate(records, start=1):
                url_val = str(rec.get("article_url") or rec.get("url") or "").strip()
                if url_val and url_val in seen_urls:
                    rejected.append({"row": idx, "title": rec.get("title"), "reason": "Duplicate URL within import batch."})
                    continue
                try:
                    item = validate_and_build_news(
                        session, rec, check_duplicate_url=True, allow_needs_location=True
                    )
                    session.add(item)
                    session.flush()
                    seen_urls.add(item.article_url)
                    if item.status == "needs_location":
                        needs_loc += 1
                    else:
                        inserted += 1
                        published_ids.append(item.id)
                except ValidationError as exc:
                    rejected.append({"row": idx, "title": rec.get("title"), "reason": exc.message})
                except IntegrityError:
                    session.rollback()
                    rejected.append({"row": idx, "title": rec.get("title"), "reason": "Duplicate article_url."})

            session.add(ImportLog(
                started_at=started,
                finished_at=utcnow(),
                source="API Bulk Import",
                fetched_count=len(records),
                added_count=inserted,
                skipped_count=len(rejected),
                needs_location_count=needs_loc,
                error_message=None,
            ))

        if published_ids:
            broadcast_live_update({
                "count": len(published_ids),
                "ids": published_ids,
                "server_time": utcnow().isoformat() + "Z",
            })

        self.write_json({
            "inserted": inserted,
            "needs_location": needs_loc,
            "rejected_count": len(rejected),
            "rejected": rejected[:50],
        })


class DistrictNewsHandler(BaseAPIHandler):
    async def get(self, district_id_str: str):
        if not district_id_str.isdigit():
            self.write_json({"error": "Invalid district id."}, status_code=400)
            return
        district_id = int(district_id_str)

        try:
            limit = min(200, max(1, int(self.get_query_argument("limit", "20"))))
            offset = max(0, int(self.get_query_argument("offset", "0")))
        except ValueError:
            limit, offset = 20, 0

        categories_raw = self.get_query_argument("categories", "")
        primary_only = self.get_query_argument("primary_only", "0") == "1"
        food_only = self.get_query_argument("food_only", "0") == "1"
        date_from = _parse_date_param(self.get_query_argument("date_from", ""))
        date_to = _parse_date_param(self.get_query_argument("date_to", ""))
        source_type = self.get_query_argument("source_type", "all").lower()
        q = self.get_query_argument("q", "")
        sort = self.get_query_argument("sort", "newest").lower()

        def _work():
            with get_session() as session:
                district = session.get(District, district_id)
                if not district:
                    return None

                cat_ids = _parse_category_filter(session, categories_raw)
                matched, recent_views = _query_filtered_news(
                    session,
                    district_id=district_id,
                    category_ids=cat_ids,
                    primary_only=primary_only,
                    food_only=food_only,
                    date_from=date_from,
                    date_to=date_to,
                    source_type=source_type,
                    q=q,
                    district_search_only=True,
                    sort=sort,
                )

                cat_counts: Counter = Counter()
                cat_objs: Dict[int, Category] = {}
                for item, _, _ in matched:
                    cat_counts[item.primary_category_id] += 1
                    if item.primary_category:
                        cat_objs[item.primary_category_id] = item.primary_category

                total_m = len(matched)
                breakdown = []
                if total_m > 0:
                    for cid, cnt in cat_counts.most_common():
                        c = cat_objs.get(cid)
                        if c:
                            breakdown.append({
                                "id": c.id,
                                "name": c.name,
                                "color": c.color,
                                "icon": c.icon,
                                "count": int(cnt),
                                "pct": round((cnt / total_m) * 100),
                            })

                weather = get_weather_for_district(session, district)
                page = matched[offset : offset + limit]

                return {
                    "district": {
                        "id": district.id,
                        "name": district.name,
                        "state": district.state,
                        "latitude": district.latitude,
                        "longitude": district.longitude,
                        "boundary_ref": district.boundary_ref,
                    },
                    "weather": weather,
                    "category_breakdown": breakdown,
                    "items": [
                        _serialize_news(item, terms, recent_views.get(item.id))
                        for item, terms, _ in page
                    ],
                    "pins": [_serialize_pin(item) for item, _, _ in matched] if offset == 0 else None,
                    "total": total_m,
                    "limit": limit,
                    "offset": offset,
                    "has_more": (offset + len(page)) < total_m,
                    "query": q.strip(),
                }

        loop = asyncio.get_running_loop()
        payload = await loop.run_in_executor(None, _work)
        if payload is None:
            self.write_json({"error": "District not found."}, status_code=404)
            return
        self.write_json(payload)


class StateNewsHandler(BaseAPIHandler):
    """Paginated news, category breakdown, district breakdown & weather for an entire Negeri (state)."""

    async def get(self, state_name_raw: str):
        from urllib.parse import unquote

        state_name = unquote(state_name_raw or "").strip()
        if not state_name:
            self.write_json({"error": "State name is required."}, status_code=400)
            return

        try:
            limit = min(200, max(1, int(self.get_query_argument("limit", "20"))))
            offset = max(0, int(self.get_query_argument("offset", "0")))
        except ValueError:
            limit, offset = 20, 0

        categories_raw = self.get_query_argument("categories", "")
        primary_only = self.get_query_argument("primary_only", "0") == "1"
        food_only = self.get_query_argument("food_only", "0") == "1"
        date_from = _parse_date_param(self.get_query_argument("date_from", ""))
        date_to = _parse_date_param(self.get_query_argument("date_to", ""))
        source_type = self.get_query_argument("source_type", "all").lower()
        q = self.get_query_argument("q", "")
        sort = self.get_query_argument("sort", "newest").lower()

        def _work():
            with get_session() as session:
                st_districts = session.execute(
                    select(District)
                    .where(func.lower(District.state) == state_name.lower())
                    .order_by(District.name)
                ).scalars().all()
                if not st_districts:
                    return None

                canonical_state = st_districts[0].state
                cat_ids = _parse_category_filter(session, categories_raw)
                matched, recent_views = _query_filtered_news(
                    session,
                    state_name=canonical_state,
                    category_ids=cat_ids,
                    primary_only=primary_only,
                    food_only=food_only,
                    date_from=date_from,
                    date_to=date_to,
                    source_type=source_type,
                    q=q,
                    district_search_only=True,
                    sort=sort,
                )

                cat_counts: Counter = Counter()
                cat_objs: Dict[int, Category] = {}
                dist_counts: Counter = Counter()
                statewide_count = 0
                for item, _, _ in matched:
                    cat_counts[item.primary_category_id] += 1
                    if item.primary_category:
                        cat_objs[item.primary_category_id] = item.primary_category
                    if item.district_id is not None:
                        dist_counts[item.district_id] += 1
                    else:
                        statewide_count += 1

                total_m = len(matched)
                breakdown = []
                if total_m > 0:
                    for cid, cnt in cat_counts.most_common():
                        c = cat_objs.get(cid)
                        if c:
                            breakdown.append({
                                "id": c.id,
                                "name": c.name,
                                "color": c.color,
                                "icon": c.icon,
                                "count": int(cnt),
                                "pct": round((cnt / total_m) * 100),
                            })

                dist_breakdown = sorted(
                    [
                        {
                            "id": d.id,
                            "name": d.name,
                            "count": int(dist_counts.get(d.id, 0)),
                        }
                        for d in st_districts
                    ],
                    key=lambda x: (-x["count"], x["name"]),
                )

                # Representative district for live weather (highest news count in state)
                rep = max(st_districts, key=lambda d: dist_counts.get(d.id, 0))
                weather = get_weather_for_district(session, rep)
                page = matched[offset : offset + limit]

                return {
                    "state": {
                        "name": canonical_state,
                        "district_count": len(st_districts),
                        "representative_district_id": rep.id,
                        "representative_district_name": rep.name,
                        "latitude": round(sum(d.latitude for d in st_districts) / len(st_districts), 5),
                        "longitude": round(sum(d.longitude for d in st_districts) / len(st_districts), 5),
                    },
                    "weather": weather,
                    "category_breakdown": breakdown,
                    "district_breakdown": dist_breakdown,
                    "statewide_count": statewide_count,
                    "items": [
                        _serialize_news(item, terms, recent_views.get(item.id))
                        for item, terms, _ in page
                    ],
                    "pins": [_serialize_pin(item) for item, _, _ in matched] if offset == 0 else None,
                    "total": total_m,
                    "limit": limit,
                    "offset": offset,
                    "has_more": (offset + len(page)) < total_m,
                    "query": q.strip(),
                }

        loop = asyncio.get_running_loop()
        payload = await loop.run_in_executor(None, _work)
        if payload is None:
            self.write_json({"error": "State not found."}, status_code=404)
            return
        self.write_json(payload)


class SearchHandler(BaseAPIHandler):
    def get(self):
        district_id_raw = self.get_query_argument("district_id", "")
        district_id = int(district_id_raw) if district_id_raw.isdigit() else None

        try:
            limit = min(200, max(1, int(self.get_query_argument("limit", "30"))))
            offset = max(0, int(self.get_query_argument("offset", "0")))
        except ValueError:
            limit, offset = 30, 0

        with get_session() as session:
            args = self.parse_common_filter_args(session)
            matched, recent_views = _query_filtered_news(
                session,
                district_id=district_id,
                category_ids=args["category_ids"],
                primary_only=args["primary_only"],
                food_only=args["food_only"],
                date_from=args["date_from"],
                date_to=args["date_to"],
                source_type=args["source_type"],
                q=args["q"],
                district_search_only=(district_id is not None),
                sort=args["sort"],
            )
            page = matched[offset : offset + limit]
            self.write_json({
                "query": args["q"].strip(),
                "district_id": district_id,
                "total": len(matched),
                "limit": limit,
                "offset": offset,
                "has_more": (offset + len(page)) < len(matched),
                "items": [
                    _serialize_news(item, terms, recent_views.get(item.id))
                    for item, terms, _ in page
                ],
            })


def _compute_popular_searches(
    session: Session,
    *,
    since: datetime,
    district_id: Optional[int] = None,
    district_ids: Optional[Set[int]] = None,
    limit: int = 10,
) -> List[Dict[str, Any]]:
    stmt = (
        select(
            Search.keyword,
            Search.district_id,
            District.name,
            District.state,
            func.count(Search.id).label("cnt"),
        )
        .outerjoin(District, Search.district_id == District.id)
        .where(Search.searched_at >= since)
    )
    if district_id is not None:
        stmt = stmt.where(Search.district_id == district_id)
    elif district_ids:
        stmt = stmt.where(Search.district_id.in_(district_ids))

    stmt = (
        stmt.group_by(Search.keyword, Search.district_id, District.name, District.state)
        .order_by(func.count(Search.id).desc(), Search.keyword.asc())
        .limit(60)
    )
    rows = session.execute(stmt).all()

    results: List[Dict[str, Any]] = []
    for kw, did, dname, state, cnt in rows:
        if not is_safe_search_keyword(kw):
            continue
        results.append({
            "keyword": kw,
            "district_id": did,
            "district_name": dname,
            "state": state,
            "label": f"{kw}, {dname}" if dname else f"{kw}, All Malaysia",
            "count": int(cnt),
        })
        if len(results) >= limit:
            break
    return results


def _compute_rising(
    session: Session,
    *,
    window_delta: timedelta,
    allowed_news_ids: Set[int],
    news_lookup: Dict[int, News],
    district_id: Optional[int] = None,
    district_ids: Optional[Set[int]] = None,
    limit: int = 8,
) -> List[Dict[str, Any]]:
    now = utcnow()
    curr_start = now - window_delta
    prev_start = now - (window_delta * 2)

    rising_entries: List[Dict[str, Any]] = []

    if allowed_news_ids:
        curr_view_rows = session.execute(
            select(View.news_id, func.count(View.id))
            .where(View.news_id.in_(allowed_news_ids), View.viewed_at >= curr_start)
            .group_by(View.news_id)
        ).all()
        prev_view_rows = session.execute(
            select(View.news_id, func.count(View.id))
            .where(
                View.news_id.in_(allowed_news_ids),
                View.viewed_at >= prev_start,
                View.viewed_at < curr_start,
            )
            .group_by(View.news_id)
        ).all()
        curr_map = {nid: int(c) for nid, c in curr_view_rows}
        prev_map = {nid: int(c) for nid, c in prev_view_rows}

        for nid, curr_cnt in curr_map.items():
            prev_cnt = prev_map.get(nid, 0)
            if curr_cnt < 2 or curr_cnt <= prev_cnt:
                continue
            item = news_lookup.get(nid)
            if not item:
                continue
            if prev_cnt == 0:
                growth_pct = curr_cnt * 100
                badge = f"+{curr_cnt} new"
            else:
                growth_pct = int(round(((curr_cnt - prev_cnt) / prev_cnt) * 100))
                badge = f"+{growth_pct}%"
            velocity = ((curr_cnt - prev_cnt) / max(prev_cnt, 1)) * (1 + 0.25 * curr_cnt)
            pcat = item.primary_category
            rising_entries.append({
                "type": "news",
                "id": item.id,
                "title": item.title,
                "district_id": item.district_id,
                "district_name": item.district.name if item.district else "",
                "state": item.district.state if item.district else "",
                "category_name": pcat.name if pcat else "",
                "category_color": pcat.color if pcat else "#4B5563",
                "category_icon": pcat.icon if pcat else "pin",
                "latitude": item.latitude,
                "longitude": item.longitude,
                "current_count": curr_cnt,
                "previous_count": prev_cnt,
                "growth_pct": growth_pct,
                "badge": badge,
                "_score": velocity,
            })

    curr_s_stmt = (
        select(Search.keyword, Search.district_id, District.name, func.count(Search.id))
        .outerjoin(District, Search.district_id == District.id)
        .where(Search.searched_at >= curr_start)
    )
    prev_s_stmt = (
        select(Search.keyword, Search.district_id, func.count(Search.id))
        .where(Search.searched_at >= prev_start, Search.searched_at < curr_start)
    )
    if district_id is not None:
        curr_s_stmt = curr_s_stmt.where(Search.district_id == district_id)
        prev_s_stmt = prev_s_stmt.where(Search.district_id == district_id)
    elif district_ids:
        curr_s_stmt = curr_s_stmt.where(Search.district_id.in_(district_ids))
        prev_s_stmt = prev_s_stmt.where(Search.district_id.in_(district_ids))

    curr_s_rows = session.execute(
        curr_s_stmt.group_by(Search.keyword, Search.district_id, District.name)
    ).all()
    prev_s_rows = session.execute(
        prev_s_stmt.group_by(Search.keyword, Search.district_id)
    ).all()
    prev_s_map = {(kw, did): int(c) for kw, did, c in prev_s_rows}

    for kw, did, dname, curr_cnt in curr_s_rows:
        if not is_safe_search_keyword(kw):
            continue
        prev_cnt = prev_s_map.get((kw, did), 0)
        if curr_cnt < 2 or curr_cnt <= prev_cnt:
            continue
        if prev_cnt == 0:
            growth_pct = curr_cnt * 100
            badge = f"+{curr_cnt} new"
        else:
            growth_pct = int(round(((curr_cnt - prev_cnt) / prev_cnt) * 100))
            badge = f"+{growth_pct}%"
        velocity = ((curr_cnt - prev_cnt) / max(prev_cnt, 1)) * (1 + 0.25 * curr_cnt)
        rising_entries.append({
            "type": "search",
            "keyword": kw,
            "district_id": did,
            "district_name": dname,
            "label": f"{kw}, {dname}" if dname else f"{kw}, All Malaysia",
            "current_count": int(curr_cnt),
            "previous_count": prev_cnt,
            "growth_pct": growth_pct,
            "badge": badge,
            "_score": velocity,
        })

    rising_entries.sort(key=lambda r: (r["_score"], r["current_count"]), reverse=True)
    cleaned = []
    for r in rising_entries[:limit]:
        r.pop("_score", None)
        cleaned.append(r)
    return cleaned


class TrendingHandler(BaseAPIHandler):
    def get(self):
        window = self.get_query_argument("window", "24h").lower()
        if window not in WINDOW_DELTAS:
            window = "24h"
        delta = WINDOW_DELTAS[window]

        scope = self.get_query_argument("scope", "all").lower()
        district_id_raw = self.get_query_argument("district_id", "")
        district_id = (
            int(district_id_raw)
            if (scope == "district" and district_id_raw.isdigit())
            else None
        )
        state_param = self.get_query_argument("state", "").strip() or None

        with get_session() as session:
            state_district_ids: Optional[Set[int]] = None
            if state_param and district_id is None:
                st_rows = session.execute(
                    select(District.id).where(func.lower(District.state) == state_param.lower())
                ).scalars().all()
                state_district_ids = set(st_rows) if st_rows else None

            args = self.parse_common_filter_args(session)
            matched, _ = _query_filtered_news(
                session,
                district_id=district_id,
                state_name=state_param if district_id is None else None,
                category_ids=args["category_ids"],
                primary_only=args["primary_only"],
                food_only=args["food_only"],
                date_from=args["date_from"],
                date_to=args["date_to"],
                source_type=args["source_type"],
                q=args["q"],
                sort="newest",
            )
            news_lookup = {item.id: item for item, _, _ in matched}
            allowed_ids = set(news_lookup.keys())

            now = utcnow()
            since = now - delta
            most_read: List[Dict[str, Any]] = []
            has_enough_activity = False

            if allowed_ids:
                vc_rows = session.execute(
                    select(View.news_id, func.count(View.id).label("cnt"))
                    .where(View.news_id.in_(allowed_ids), View.viewed_at >= since)
                    .group_by(View.news_id)
                    .order_by(func.count(View.id).desc())
                    .limit(10)
                ).all()

                min_activity = 5 if (district_id is None and state_param is None) else 1
                if len(vc_rows) >= min_activity:
                    has_enough_activity = True
                    for nid, cnt in vc_rows:
                        item = news_lookup[nid]
                        most_read.append(_serialize_news(item, window_views=int(cnt)))
                else:
                    for item, _, _ in matched[:10]:
                        most_read.append(_serialize_news(item, window_views=0))

            popular_searches = _compute_popular_searches(
                session, since=since, district_id=district_id, district_ids=state_district_ids, limit=10
            )
            if not popular_searches and window == "24h":
                popular_searches = _compute_popular_searches(
                    session, since=now - timedelta(days=30), district_id=district_id, district_ids=state_district_ids, limit=10
                )

            rising = _compute_rising(
                session,
                window_delta=delta,
                allowed_news_ids=allowed_ids,
                news_lookup=news_lookup,
                district_id=district_id,
                district_ids=state_district_ids,
                limit=8,
            )

            day_ago = now - timedelta(hours=24)
            latest_raw = [
                item for item, _, _ in matched
                if item.created_at and item.created_at >= day_ago
            ]
            latest_raw.sort(key=lambda x: (x.created_at, x.id), reverse=True)
            latest_updates = [_serialize_news(item) for item in latest_raw[:15]]

            self.write_json({
                "window": window,
                "scope": "district" if district_id is not None else ("state" if state_param else "all"),
                "district_id": district_id,
                "state": state_param,
                "has_enough_activity": has_enough_activity,
                "most_read": most_read,
                "popular_searches": popular_searches,
                "rising": rising,
                "latest_updates": latest_updates,
                "updated_at": now.isoformat() + "Z",
            })


class TrendingSearchesHandler(BaseAPIHandler):
    def get(self):
        window = self.get_query_argument("window", "7d").lower()
        delta = WINDOW_DELTAS.get(window, WINDOW_DELTAS["7d"])
        district_id_raw = self.get_query_argument("district_id", "")
        district_id = int(district_id_raw) if district_id_raw.isdigit() else None

        with get_session() as session:
            popular = _compute_popular_searches(
                session, since=utcnow() - delta, district_id=district_id, limit=10
            )
            self.write_json({
                "window": window,
                "district_id": district_id,
                "popular_searches": popular,
            })


class RecordViewHandler(BaseAPIHandler):
    def post(self):
        try:
            body = self.read_json_body()
            news_id = int(body.get("news_id"))
        except (ValidationError, TypeError, ValueError):
            self.write_json({"error": "Valid integer news_id is required."}, status_code=400)
            return

        with get_session() as session:
            item = session.get(News, news_id)
            if not item:
                self.write_json({"error": "News item not found."}, status_code=404)
                return
            session.add(View(news_id=item.id, viewed_at=utcnow()))
            item.view_count = (item.view_count or 0) + 1
            session.flush()
            self.write_json({"news_id": item.id, "view_count": item.view_count}, status_code=201)


class RecordSearchHandler(BaseAPIHandler):
    def post(self):
        try:
            body = self.read_json_body()
        except ValidationError as exc:
            self.write_json({"error": exc.message}, status_code=400)
            return

        keyword = normalize_keyword(str(body.get("keyword") or ""))
        if len(keyword) < 2:
            self.write_json({"recorded": False, "reason": "Keyword too short."})
            return

        district_id = body.get("district_id")
        if district_id is not None and str(district_id).strip() != "":
            try:
                district_id = int(district_id)
            except (TypeError, ValueError):
                district_id = None
        else:
            district_id = None

        with get_session() as session:
            if district_id is not None and not session.get(District, district_id):
                district_id = None
            session.add(Search(keyword=keyword, district_id=district_id, searched_at=utcnow()))
            self.write_json({"recorded": True, "keyword": keyword, "district_id": district_id}, status_code=201)


class ImportStatusHandler(BaseAPIHandler):
    def get(self):
        include_cov = self.get_query_argument("coverage", "1") != "0"
        with get_session() as session:
            payload = _get_import_status_payload(session, include_coverage=include_cov)
            self.write_json(payload)


class TriggerImportHandler(BaseAPIHandler):
    async def post(self):
        if not self.require_admin():
            return
        loop = asyncio.get_running_loop()

        def _on_pub(ids: List[int]):
            broadcast_live_update({
                "count": len(ids),
                "ids": ids,
                "server_time": utcnow().isoformat() + "Z",
            })

        result = await loop.run_in_executor(
            None, lambda: run_live_import(on_published=_on_pub)
        )
        self.write_json(result)


class AdminNeedsLocationHandler(BaseAPIHandler):
    def get(self):
        if not self.require_admin():
            return
        with get_session() as session:
            rows = session.execute(
                select(News)
                .options(
                    joinedload(News.primary_category).joinedload(Category.group),
                    joinedload(News.tag_links).joinedload(NewsTag.category),
                )
                .where(News.status == "needs_location")
                .order_by(News.created_at.desc())
            ).scalars().unique().all()
            self.write_json({
                "items": [_serialize_news(r) for r in rows],
                "total": len(rows),
            })


class AdminLowConfidenceHandler(BaseAPIHandler):
    """Published items flagged with low classification_confidence (< 0.55) for owner review."""

    def get(self):
        if not self.require_admin():
            return
        with get_session() as session:
            rows = session.execute(
                select(News)
                .options(
                    joinedload(News.primary_category).joinedload(Category.group),
                    joinedload(News.district),
                    joinedload(News.tag_links).joinedload(NewsTag.category),
                )
                .where(
                    News.status == "published",
                    News.classification_confidence < LOW_CONFIDENCE_THRESHOLD,
                )
                .order_by(News.classification_confidence.asc(), News.created_at.desc())
                .limit(50)
            ).scalars().unique().all()
            self.write_json({
                "items": [_serialize_news(r) for r in rows],
                "total": len(rows),
            })


class AdminClassifyNewsHandler(BaseAPIHandler):
    """One-click owner reclassification (primary category + up to 2 secondary tags)."""

    def post(self, news_id_str: str):
        if not self.require_admin():
            return
        if not news_id_str.isdigit():
            self.write_json({"error": "Invalid news id."}, status_code=400)
            return
        try:
            body = self.read_json_body()
            primary_cat_id = int(body.get("primary_category_id"))
        except (ValidationError, TypeError, ValueError):
            self.write_json({"error": "Valid primary_category_id is required."}, status_code=400)
            return

        raw_tags = body.get("secondary_tag_ids") or []
        sec_ids: List[int] = []
        for t in raw_tags:
            try:
                tid = int(t)
                if tid != primary_cat_id and tid not in sec_ids:
                    sec_ids.append(tid)
            except (TypeError, ValueError):
                continue
            if len(sec_ids) >= 2:
                break

        with get_session() as session:
            item = session.execute(
                select(News)
                .options(
                    joinedload(News.primary_category).joinedload(Category.group),
                    joinedload(News.district),
                    joinedload(News.tag_links).joinedload(NewsTag.category),
                )
                .where(News.id == int(news_id_str))
            ).unique().scalar_one_or_none()
            if not item:
                self.write_json({"error": "News item not found."}, status_code=404)
                return

            pcat = session.get(Category, primary_cat_id)
            if not pcat:
                self.write_json({"error": "Category not found."}, status_code=404)
                return

            item.primary_category_id = pcat.id
            item.classification_confidence = 1.0
            item.updated_at = utcnow()
            item.tag_links.clear()
            session.flush()
            for tid in sec_ids:
                if session.get(Category, tid):
                    item.tag_links.append(NewsTag(news_id=item.id, category_id=tid))
            session.flush()

            reloaded = session.execute(
                select(News)
                .options(
                    joinedload(News.primary_category).joinedload(Category.group),
                    joinedload(News.district),
                    joinedload(News.tag_links).joinedload(NewsTag.category),
                )
                .where(News.id == item.id)
            ).unique().scalar_one()
            self.write_json({"item": _serialize_news(reloaded)})


class AdminAssignLocationHandler(BaseAPIHandler):
    """Assign a rejected/unlocated article either to a specific District (appears in that District + its State)
    OR directly to a State/Negeri (state-wide news: appears in that State, NOT inside individual districts)."""

    def post(self, news_id_str: str):
        if not self.require_admin():
            return
        if not news_id_str.isdigit():
            self.write_json({"error": "Invalid news id."}, status_code=400)
            return
        try:
            body = self.read_json_body()
        except ValidationError as exc:
            self.write_json({"error": exc.message}, status_code=400)
            return

        scope = str(body.get("scope") or "").strip().lower()
        raw_state = str(body.get("state") or body.get("state_name") or "").strip()
        raw_dist_id = body.get("district_id")
        if not scope:
            scope = "state" if (raw_state and not raw_dist_id) else "district"

        with get_session() as session:
            item = session.execute(
                select(News)
                .options(
                    joinedload(News.primary_category).joinedload(Category.group),
                    joinedload(News.district),
                    joinedload(News.tag_links).joinedload(NewsTag.category),
                )
                .where(News.id == int(news_id_str))
            ).unique().scalar_one_or_none()
            if not item:
                self.write_json({"error": "News item not found."}, status_code=404)
                return

            place_name = str(body.get("place_name") or "").strip()
            raw_lat = body.get("latitude")
            raw_lon = body.get("longitude")
            now = utcnow()

            if scope == "state":
                if not raw_state:
                    self.write_json({"error": "Valid Malaysian state name is required for state-level assignment."}, status_code=400)
                    return
                st_districts = session.execute(
                    select(District).where(func.lower(District.state) == raw_state.lower())
                ).scalars().all()
                if not st_districts:
                    self.write_json({"error": f"State not found: {raw_state}"}, status_code=404)
                    return
                canonical_state = st_districts[0].state
                item.district_id = None
                item.district = None
                item.state_name = canonical_state
                if raw_lat is not None and raw_lon is not None and str(raw_lat).strip() != "":
                    item.latitude = float(raw_lat)
                    item.longitude = float(raw_lon)
                else:
                    item.latitude = round(sum(d.latitude for d in st_districts) / len(st_districts), 5)
                    item.longitude = round(sum(d.longitude for d in st_districts) / len(st_districts), 5)
                item.location_accuracy = "state_wide"
                item.place_name = place_name or f"{canonical_state} (State-wide)"
                item.status = "published"
                item.created_at = now
                item.updated_at = now
            else:
                try:
                    district_id = int(raw_dist_id)
                except (TypeError, ValueError):
                    self.write_json({"error": "Valid integer district_id is required."}, status_code=400)
                    return
                district = session.get(District, district_id)
                if not district:
                    self.write_json({"error": "District not found."}, status_code=404)
                    return

                if raw_lat is not None and raw_lon is not None and str(raw_lat).strip() != "":
                    item.latitude = float(raw_lat)
                    item.longitude = float(raw_lon)
                    item.location_accuracy = body.get("location_accuracy") or "exact"
                    item.place_name = place_name or f"{district.name}, {district.state}"
                else:
                    item.latitude = district.latitude
                    item.longitude = district.longitude
                    item.location_accuracy = "district_center"
                    item.place_name = place_name or f"{district.name}, {district.state}"

                item.district_id = district.id
                item.district = district
                item.state_name = district.state
                item.status = "published"
                item.created_at = now
                item.updated_at = now

            session.flush()
            serialized = _serialize_news(item)

        broadcast_live_update({
            "count": 1,
            "ids": [serialized["id"]],
            "server_time": utcnow().isoformat() + "Z",
        })
        self.write_json({"item": serialized})


class AdminRejectLocationHandler(BaseAPIHandler):
    def post(self, news_id_str: str):
        if not self.require_admin():
            return
        if not news_id_str.isdigit():
            self.write_json({"error": "Invalid news id."}, status_code=400)
            return
        with get_session() as session:
            item = session.get(News, int(news_id_str))
            if not item:
                self.write_json({"error": "News item not found."}, status_code=404)
                return
            item.status = "rejected"
            item.updated_at = utcnow()
            session.flush()
            self.write_json({"id": item.id, "status": "rejected"})


class AdminAutoDetectLocationsHandler(BaseAPIHandler):
    """Automatically read queued articles, extract place names, geocode in Malaysia,
    and publish matched items onto the map."""

    async def post(self, news_id_str: Optional[str] = None):
        if not self.require_admin():
            return
        news_id = int(news_id_str) if (news_id_str and news_id_str.isdigit()) else None
        try:
            body = self.read_json_body() if self.request.body else {}
        except ValidationError:
            body = {}
        reject_foreign = bool(body.get("reject_foreign", True))

        def _on_pub(ids: List[int]):
            broadcast_live_update({
                "count": len(ids),
                "ids": ids,
                "server_time": utcnow().isoformat() + "Z",
            })

        loop = asyncio.get_running_loop()
        result = await loop.run_in_executor(
            None,
            lambda: auto_detect_needs_location_queue(
                news_id=news_id,
                reject_foreign=reject_foreign,
                on_published=_on_pub,
            ),
        )
        self.write_json(result)


class AdminCategoryStatsHandler(BaseAPIHandler):
    """Per-category article statistics for the Admin Dashboard, filterable by Day, Week, or All Time."""

    def get(self):
        if not self.require_admin():
            return

        period = self.get_query_argument("period", "week").strip().lower()
        if period not in ("day", "week", "all"):
            period = "week"

        date_raw = self.get_query_argument("date", "").strip()
        anchor_date = _parse_date_param(date_raw)

        with get_session() as session:
            all_cats = session.execute(
                select(Category)
                .options(joinedload(Category.group))
                .order_by(Category.group_id.asc(), Category.id.asc())
            ).scalars().unique().all()

            latest_pub = session.execute(
                select(func.max(News.published_date)).where(News.status == "published")
            ).scalar_one()

            _, today_my = get_rolling_5yr_window()
            if anchor_date is None:
                anchor_date = latest_pub or today_my

            if period == "day":
                range_start = anchor_date
                range_end = anchor_date
                prev_start = anchor_date - timedelta(days=1)
                prev_end = anchor_date - timedelta(days=1)
            elif period == "week":
                range_end = anchor_date
                range_start = anchor_date - timedelta(days=6)
                prev_end = range_start - timedelta(days=1)
                prev_start = prev_end - timedelta(days=6)
            else:
                range_start = None
                range_end = None
                prev_start = None
                prev_end = None

            def _count_window(d_start: Optional[date], d_end: Optional[date]) -> Tuple[Dict[int, int], Dict[int, int]]:
                prim_stmt = (
                    select(News.primary_category_id, func.count(News.id))
                    .where(News.status == "published")
                )
                tag_stmt = (
                    select(NewsTag.category_id, func.count(func.distinct(NewsTag.news_id)))
                    .join(News, NewsTag.news_id == News.id)
                    .where(News.status == "published")
                )
                if d_start is not None:
                    prim_stmt = prim_stmt.where(News.published_date >= d_start)
                    tag_stmt = tag_stmt.where(News.published_date >= d_start)
                if d_end is not None:
                    prim_stmt = prim_stmt.where(News.published_date <= d_end)
                    tag_stmt = tag_stmt.where(News.published_date <= d_end)

                prim_rows = session.execute(prim_stmt.group_by(News.primary_category_id)).all()
                tag_rows = session.execute(tag_stmt.group_by(NewsTag.category_id)).all()
                return (
                    {int(cid): int(cnt) for cid, cnt in prim_rows if cid is not None},
                    {int(cid): int(cnt) for cid, cnt in tag_rows if cid is not None},
                )

            cur_prim, cur_tags = _count_window(range_start, range_end)
            prev_prim, _ = _count_window(prev_start, prev_end) if prev_start is not None else ({}, {})

            total_cur = sum(cur_prim.values())
            total_prev = sum(prev_prim.values()) if prev_start is not None else None

            cat_stats = []
            for c in all_cats:
                cnt = cur_prim.get(c.id, 0)
                p_cnt = prev_prim.get(c.id, 0) if prev_start is not None else None
                delta = (cnt - p_cnt) if p_cnt is not None else None
                share_pct = round((cnt * 100.0 / total_cur), 1) if total_cur > 0 else 0.0
                cat_stats.append({
                    "id": c.id,
                    "name": c.name,
                    "group_name": c.group.name if c.group else "",
                    "color": c.color,
                    "count": cnt,
                    "secondary_tag_count": cur_tags.get(c.id, 0),
                    "prev_count": p_cnt,
                    "delta": delta,
                    "share_pct": share_pct,
                })

            # 7-day daily volume series for Week mode (and helpful context for Day mode)
            series_end = anchor_date
            series_start = anchor_date - timedelta(days=6)
            day_rows = session.execute(
                select(News.published_date, func.count(News.id))
                .where(
                    News.status == "published",
                    News.published_date >= series_start,
                    News.published_date <= series_end,
                )
                .group_by(News.published_date)
            ).all()
            day_map = {d: int(cnt) for d, cnt in day_rows if d is not None}
            daily_series = []
            for offset in range(7):
                d_cur = series_start + timedelta(days=offset)
                daily_series.append({
                    "date": d_cur.isoformat(),
                    "label": d_cur.strftime("%a %d %b"),
                    "short_label": d_cur.strftime("%a"),
                    "count": day_map.get(d_cur, 0),
                    "is_anchor": d_cur == anchor_date,
                })

        self.write_json({
            "period": period,
            "anchor_date": anchor_date.isoformat(),
            "latest_published_date": latest_pub.isoformat() if latest_pub else today_my.isoformat(),
            "range_start": range_start.isoformat() if range_start else None,
            "range_end": range_end.isoformat() if range_end else None,
            "prev_start": prev_start.isoformat() if prev_start else None,
            "prev_end": prev_end.isoformat() if prev_end else None,
            "total": total_cur,
            "prev_total": total_prev,
            "categories": cat_stats,
            "daily_series": daily_series,
        })


class AdminRejectedNewsHandler(BaseAPIHandler):
    """Date-sortable, filterable table of rejected / unlocated articles so the owner
    can review by date and accept any item onto the live map in one click."""

    def get(self):
        if not self.require_admin():
            return
        sort = self.get_query_argument("sort", "date_desc").lower()
        source_type = self.get_query_argument("source_type", "all").lower()
        q = self.get_query_argument("q", "").strip().lower()
        date_from = _parse_date_param(self.get_query_argument("date_from", ""))
        date_to = _parse_date_param(self.get_query_argument("date_to", ""))

        try:
            limit = min(200, max(1, int(self.get_query_argument("limit", "25"))))
            offset = max(0, int(self.get_query_argument("offset", "0")))
        except ValueError:
            limit, offset = 25, 0

        with get_session() as session:
            stmt = (
                select(News)
                .options(
                    joinedload(News.primary_category).joinedload(Category.group),
                    selectinload(News.tag_links).joinedload(NewsTag.category),
                )
                .where(News.status.in_(("rejected", "needs_location")))
            )

            if source_type == "real":
                stmt = stmt.where(News.is_sample.is_(False))
            elif source_type == "sample":
                stmt = stmt.where(News.is_sample.is_(True))
            if date_from is not None:
                stmt = stmt.where(News.published_date >= date_from)
            if date_to is not None:
                stmt = stmt.where(News.published_date <= date_to)

            if sort == "date_asc":
                stmt = stmt.order_by(News.published_date.asc(), News.id.asc())
            elif sort == "created_desc":
                stmt = stmt.order_by(News.created_at.desc(), News.id.desc())
            elif sort == "created_asc":
                stmt = stmt.order_by(News.created_at.asc(), News.id.asc())
            else:
                stmt = stmt.order_by(News.published_date.desc(), News.created_at.desc(), News.id.desc())

            rows = session.execute(stmt).scalars().all()

            if q:
                rows = [
                    r for r in rows
                    if q in (r.title or "").lower()
                    or q in (r.summary or "").lower()
                    or q in (r.source_name or "").lower()
                    or q in (r.primary_category.name.lower() if r.primary_category else "")
                ]

            total = len(rows)
            page = rows[offset : offset + limit]
            self.write_json({
                "items": [_serialize_news(r) for r in page],
                "total": total,
                "limit": limit,
                "offset": offset,
                "has_more": (offset + len(page)) < total,
                "sort": sort,
            })


class WeatherBatchHandler(BaseAPIHandler):
    async def get(self):
        refresh = self.get_query_argument("refresh", "1") != "0"
        loop = asyncio.get_running_loop()

        def _fetch():
            with get_session() as session:
                weather_map = get_batch_weather(session, force_refresh_stale=refresh)
                available_count = sum(1 for w in weather_map.values() if not w.get("unavailable"))
                return {
                    "weather": {str(k): v for k, v in weather_map.items()},
                    "available_count": available_count,
                    "total": len(weather_map),
                }

        payload = await loop.run_in_executor(None, _fetch)
        self.write_json(payload)


class WeatherCoordsHandler(BaseAPIHandler):
    async def get(self):
        try:
            lat = float(self.get_query_argument("lat"))
            lon = float(self.get_query_argument("lon"))
        except (ValueError, tornado.web.MissingArgumentError):
            self.write_json({"error": "Numeric lat and lon query params are required."}, status_code=400)
            return
        loop = asyncio.get_running_loop()
        weather = await loop.run_in_executor(None, lambda: get_weather_for_coords(lat, lon))
        self.write_json({"weather": weather})


class WeatherDistrictHandler(BaseAPIHandler):
    async def get(self, district_id_str: str):
        if not district_id_str.isdigit():
            self.write_json({"error": "Invalid district id."}, status_code=400)
            return
        did = int(district_id_str)
        loop = asyncio.get_running_loop()

        def _fetch():
            with get_session() as session:
                district = session.get(District, did)
                if not district:
                    return None
                return get_weather_for_district(session, district)

        weather = await loop.run_in_executor(None, _fetch)
        if weather is None:
            self.write_json({"error": "District not found."}, status_code=404)
            return
        self.write_json({"weather": weather})


class PlacesHandler(BaseAPIHandler):
    """Curated, highly rated Malaysian Tourism, Food, and Culture & Heritage places."""

    def get(self):
        district_id_raw = self.get_query_argument("district_id", "")
        district_id = int(district_id_raw) if district_id_raw.isdigit() else None
        state_param = self.get_query_argument("state", "").strip()
        place_type = self.get_query_argument("place_type", "all").strip().lower()
        q = self.get_query_argument("q", "").strip().lower()

        with get_session() as session:
            stmt = (
                select(Place)
                .options(joinedload(Place.district))
                .order_by(Place.rating.desc(), Place.review_count.desc(), Place.name.asc())
            )
            if district_id is not None:
                stmt = stmt.where(Place.district_id == district_id)
            elif state_param:
                stmt = stmt.where(func.lower(Place.state) == state_param.lower())

            rows = session.execute(stmt).scalars().all()
            counts_by_type = {"tourism": 0, "food": 0, "culture": 0}
            for r in rows:
                if r.place_type in counts_by_type:
                    counts_by_type[r.place_type] += 1

            if place_type in ("tourism", "food", "culture"):
                rows = [r for r in rows if r.place_type == place_type]

            if q:
                rows = [
                    r for r in rows
                    if q in (r.name or "").lower()
                    or q in (r.summary or "").lower()
                    or q in (r.highlights or "").lower()
                    or q in (r.state or "").lower()
                    or (r.district and q in r.district.name.lower())
                ]

            payload = [
                {
                    "id": p.id,
                    "name": p.name,
                    "place_type": p.place_type,
                    "district_id": p.district_id,
                    "district_name": p.district.name if p.district else "",
                    "state": p.state,
                    "latitude": p.latitude,
                    "longitude": p.longitude,
                    "rating": round(float(p.rating), 1),
                    "review_count": int(p.review_count or 0),
                    "summary": p.summary,
                    "highlights": [h.strip() for h in (p.highlights or "").split(",") if h.strip()],
                    "best_time": p.best_time,
                    "image_url": p.image_url,
                    "source_url": p.source_url,
                }
                for p in rows
            ]
            self.write_json({
                "places": payload,
                "total": len(payload),
                "counts_by_type": counts_by_type,
            })


class TimelineHandler(BaseAPIHandler):
    """Year-by-year and monthly article timeline counts for researcher trend charts."""

    def get(self):
        district_id_raw = self.get_query_argument("district_id", "")
        district_id = int(district_id_raw) if district_id_raw.isdigit() else None
        state_param = self.get_query_argument("state", "").strip() or None

        with get_session() as session:
            args = self.parse_common_filter_args(session)
            matched, _ = _query_filtered_news(
                session,
                district_id=district_id,
                state_name=state_param if district_id is None else None,
                category_ids=args["category_ids"],
                primary_only=args["primary_only"],
                food_only=args["food_only"],
                date_from=args["date_from"],
                date_to=args["date_to"],
                source_type=args["source_type"],
                q=args["q"],
                district_search_only=(district_id is not None or state_param is not None),
                sort="newest",
            )

            min_d, max_d = get_rolling_5yr_window()
            years = list(range(min_d.year, max_d.year + 1))
            by_year_map = {y: {"year": y, "total": 0, "real": 0, "sample": 0} for y in years}
            by_month_map: Dict[str, int] = {}

            for item, _, _ in matched:
                y = item.published_date.year
                if y not in by_year_map:
                    by_year_map[y] = {"year": y, "total": 0, "real": 0, "sample": 0}
                by_year_map[y]["total"] += 1
                if item.is_sample:
                    by_year_map[y]["sample"] += 1
                else:
                    by_year_map[y]["real"] += 1
                ym = item.published_date.strftime("%Y-%m")
                by_month_map[ym] = by_month_map.get(ym, 0) + 1

            self.write_json({
                "total": len(matched),
                "by_year": [by_year_map[y] for y in sorted(by_year_map.keys())],
                "by_month": [
                    {"month": ym, "count": cnt}
                    for ym, cnt in sorted(by_month_map.items())[-12:]
                ],
            })


class ExportHandler(BaseAPIHandler):
    """Export filtered Malaysia news results as CSV or JSON for researchers."""

    def get(self):
        fmt = self.get_query_argument("format", "csv").strip().lower()
        district_id_raw = self.get_query_argument("district_id", "")
        district_id = int(district_id_raw) if district_id_raw.isdigit() else None
        state_param = self.get_query_argument("state", "").strip() or None

        with get_session() as session:
            args = self.parse_common_filter_args(session)
            matched, _ = _query_filtered_news(
                session,
                district_id=district_id,
                state_name=state_param if district_id is None else None,
                category_ids=args["category_ids"],
                primary_only=args["primary_only"],
                food_only=args["food_only"],
                date_from=args["date_from"],
                date_to=args["date_to"],
                source_type=args["source_type"],
                q=args["q"],
                district_search_only=(district_id is not None or state_param is not None),
                sort=args["sort"],
            )
            records = [_serialize_news(item) for item, _, _ in matched]

        scope_slug = "malaysia"
        if state_param:
            scope_slug = state_param.lower().replace(" ", "_").replace(".", "")
        elif district_id is not None and records:
            scope_slug = (records[0].get("district_name") or f"district_{district_id}").lower().replace(" ", "_")

        if fmt == "json":
            self.set_header("Content-Type", "application/json; charset=utf-8")
            self.set_header("Content-Disposition", f'attachment; filename="malaysia_news_{scope_slug}.json"')
            self.finish(json.dumps({"total": len(records), "items": records}, ensure_ascii=False, indent=2))
            return

        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow([
            "id", "published_date", "title", "primary_category", "secondary_tags",
            "district", "state", "place_name", "latitude", "longitude",
            "location_accuracy", "source_name", "article_url", "view_count", "is_sample", "summary",
        ])
        for r in records:
            sec = "; ".join(t["name"] for t in (r.get("tags") or []))
            writer.writerow([
                r["id"], r["published_date"], r["title"], r["category_name"], sec,
                r["district_name"], r["state"], r["place_name"], r["latitude"], r["longitude"],
                r["location_accuracy"], r["source_name"], r["article_url"], r["view_count"],
                "true" if r["is_sample"] else "false", r["summary"],
            ])
        self.set_header("Content-Type", "text/csv; charset=utf-8")
        self.set_header("Content-Disposition", f'attachment; filename="malaysia_news_{scope_slug}.csv"')
        self.finish("\ufeff" + buf.getvalue())


def make_app() -> tornado.web.Application:
    return tornado.web.Application(
        [
            (r"/", IndexHandler),
            (r"/login", LoginPageHandler),
            (r"/admin", AdminPageHandler),
            (r"/api/auth/me", AuthMeHandler),
            (r"/api/auth/signup", AuthSignupHandler),
            (r"/api/auth/login", AuthLoginHandler),
            (r"/api/auth/logout", AuthLogoutHandler),
            (r"/api/auth/forgot-password", AuthForgotPasswordHandler),
            (r"/api/auth/reset-password", AuthResetPasswordHandler),
            (r"/api/geojson", GeoJSONHandler),
            (r"/api/geojson/states", StatesGeoJSONHandler),
            (r"/api/stream", LiveStreamHandler),
            (r"/api/categories", CategoriesHandler),
            (r"/api/categories/counts", CategoryCountsHandler),
            (r"/api/districts", DistrictsHandler),
            (r"/api/districts/([0-9]+)/news", DistrictNewsHandler),
            (r"/api/states", StatesHandler),
            (r"/api/states/([^/]+)/news", StateNewsHandler),
            (r"/api/places", PlacesHandler),
            (r"/api/timeline", TimelineHandler),
            (r"/api/export", ExportHandler),
            (r"/api/map/pins", MapPinsHandler),
            (r"/api/news/images", NewsImagesHandler),
            (r"/api/news", NewsListHandler),
            (r"/api/news/since", NewsSinceHandler),
            (r"/api/news/import", NewsImportHandler),
            (r"/api/search", SearchHandler),
            (r"/api/trending", TrendingHandler),
            (r"/api/trending/searches", TrendingSearchesHandler),
            (r"/api/views", RecordViewHandler),
            (r"/api/searches", RecordSearchHandler),
            (r"/api/import/status", ImportStatusHandler),
            (r"/api/import/run", TriggerImportHandler),
            (r"/api/admin/auth/status", AdminAuthStatusHandler),
            (r"/api/admin/auth/login", AdminLoginHandler),
            (r"/api/admin/auth/logout", AdminLogoutHandler),
            (r"/api/admin/needs-location", AdminNeedsLocationHandler),
            (r"/api/admin/rejected", AdminRejectedNewsHandler),
            (r"/api/admin/stats/categories", AdminCategoryStatsHandler),
            (r"/api/admin/needs-location/auto-detect", AdminAutoDetectLocationsHandler),
            (r"/api/admin/needs-location/([0-9]+)/auto-detect", AdminAutoDetectLocationsHandler),
            (r"/api/admin/needs-location/([0-9]+)/assign", AdminAssignLocationHandler),
            (r"/api/admin/needs-location/([0-9]+)/reject", AdminRejectLocationHandler),
            (r"/api/admin/news/([0-9]+)/accept", AdminAssignLocationHandler),
            (r"/api/admin/news/([0-9]+)/auto-detect", AdminAutoDetectLocationsHandler),
            (r"/api/admin/low-confidence", AdminLowConfidenceHandler),
            (r"/api/admin/news/([0-9]+)/classify", AdminClassifyNewsHandler),
            (r"/api/weather/batch", WeatherBatchHandler),
            (r"/api/weather/coords", WeatherCoordsHandler),
            (r"/api/weather/([0-9]+)", WeatherDistrictHandler),
            (r"/static/(.*)", tornado.web.StaticFileHandler, {"path": str(STATIC_DIR)}),
        ],
        cookie_secret=COOKIE_SECRET,
        debug=False,
    )
