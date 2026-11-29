"""Live & backfill news importer (Malaysian news, lifestyle & food RSS feeds + GDELT).

Runs automatically every 15 minutes via the server scheduler and can also be
triggered manually via the Admin page or CLI. Each source runs independently;
failures are logged in import_log without stopping other sources.
"""
from datetime import date, datetime
from email.utils import parsedate_to_datetime
import html
import re
import threading
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse
import xml.etree.ElementTree as ET

import requests
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from backend.config import LIVE_IMPORT_SOURCES, get_rolling_5yr_window
from backend.db import get_session
from backend.geo_reader import fetch_article_image
from backend.location_matcher import LocationMatcher, classify_categories, clean_summary
from backend.models import Category, ImportLog, News, NewsTag, utcnow
from backend.validation import is_valid_url

_IMG_SRC_RE = re.compile(r'<img[^>]+src=["\']([^"\']+)["\']', re.IGNORECASE)
_TRACKING_PARAMS = {"fbclid", "gclid", "mc_cid", "mc_eid", "ref", "source"}


def _normalize_url(raw_url: str) -> str:
    """Strip tracking query params & fragments so the same article URL isn't imported twice."""
    u = (raw_url or "").strip()
    if not u:
        return u
    try:
        parsed = urlparse(u)
        cleaned_qs = [
            (k, v)
            for k, v in parse_qsl(parsed.query, keep_blank_values=False)
            if not k.lower().startswith("utm_") and k.lower() not in _TRACKING_PARAMS
        ]
        return urlunparse((
            parsed.scheme,
            parsed.netloc,
            parsed.path,
            parsed.params,
            urlencode(cleaned_qs),
            "",
        ))
    except Exception:
        return u


def _normalize_title(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (title or "").lower()).strip()

_IMPORT_LOCK = threading.Lock()
_USER_AGENT = "MalaysiaNewsHistoryMap/3.0 (+https://localhost/malaysia-news-map)"


def _parse_rss_date(raw: Optional[str]) -> Optional[date]:
    if not raw or not raw.strip():
        return None
    text = raw.strip()
    try:
        return parsedate_to_datetime(text).date()
    except Exception:
        pass
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).date()
    except Exception:
        pass
    for fmt in ("%Y-%m-%d", "%Y%m%dT%H%M%SZ", "%Y%m%d"):
        try:
            return datetime.strptime(text[: len(fmt)], fmt).date()
        except ValueError:
            continue
    return None


def _strip_ns(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def fetch_rss_items(url: str, default_source: str, timeout: int = 12) -> List[Dict[str, Any]]:
    resp = requests.get(url, headers={"User-Agent": _USER_AGENT}, timeout=timeout)
    resp.raise_for_status()
    root = ET.fromstring(resp.content)
    items: List[Dict[str, Any]] = []

    for elem in root.iter():
        tag = _strip_ns(elem.tag)
        if tag not in ("item", "entry"):
            continue
        title = ""
        link = ""
        desc = ""
        pub = ""
        image_url = ""
        for child in elem:
            ctag = _strip_ns(child.tag)
            if ctag == "title" and child.text:
                title = child.text.strip()
            elif ctag == "link":
                if child.text and child.text.strip():
                    link = child.text.strip()
                elif child.attrib.get("href"):
                    link = child.attrib["href"].strip()
            elif ctag in ("description", "summary", "encoded") and child.text:
                raw_txt = child.text.strip()
                if len(raw_txt) > len(desc):
                    desc = raw_txt
                if not image_url:
                    m_img = _IMG_SRC_RE.search(html.unescape(raw_txt))
                    if m_img and is_valid_url(m_img.group(1)):
                        image_url = m_img.group(1).strip()
            elif ctag in ("content", "thumbnail", "enclosure"):
                cand_u = (child.attrib.get("url") or "").strip()
                ctype = (child.attrib.get("type") or "").lower()
                if cand_u and is_valid_url(cand_u) and (not ctype or "image" in ctype or ctag in ("content", "thumbnail")):
                    if not image_url:
                        image_url = cand_u
            elif ctag in ("pubdate", "published", "updated", "date") and child.text:
                if not pub:
                    pub = child.text.strip()

        if title and link:
            items.append({
                "title": title,
                "url": link,
                "description": desc,
                "image_url": image_url or None,
                "published_date": _parse_rss_date(pub) or datetime.utcnow().date(),
                "source_name": default_source,
            })
    return items


def fetch_gdelt_items(
    url: str,
    *,
    max_records: int = 50,
    timespan: str = "7d",
    query: str = '(Malaysia OR Sabah OR Sarawak OR Selangor OR Johor OR Penang OR Perak OR Kedah OR Kelantan OR Terengganu OR Pahang OR Melaka OR "Kuala Lumpur" OR Putrajaya) sourcecountry:MY sourcelang:english',
    timeout: int = 14,
) -> List[Dict[str, Any]]:
    params = {
        "query": query,
        "mode": "artlist",
        "maxrecords": str(max_records),
        "timespan": timespan,
        "format": "json",
        "sort": "datedesc",
    }
    resp = requests.get(url, params=params, headers={"User-Agent": _USER_AGENT}, timeout=timeout)
    resp.raise_for_status()
    data = resp.json()
    articles = data.get("articles") or []
    items: List[Dict[str, Any]] = []
    for art in articles:
        title = (art.get("title") or "").strip()
        link = (art.get("url") or "").strip()
        seen = art.get("seendate") or ""
        domain = (art.get("domain") or "GDELT Malaysia").strip()
        social_img = (art.get("socialimage") or "").strip()
        pub_dt = _parse_rss_date(seen) or datetime.utcnow().date()
        if title and link:
            items.append({
                "title": title,
                "url": link,
                "description": title,
                "image_url": social_img if is_valid_url(social_img) else None,
                "published_date": pub_dt,
                "source_name": domain,
            })
    return items


def run_live_import(
    sources: Optional[List[Dict[str, Any]]] = None,
    *,
    on_published: Optional[Callable[[List[int]], None]] = None,
) -> Dict[str, Any]:
    """Execute one full live-import pass across all configured sources."""
    if not _IMPORT_LOCK.acquire(blocking=False):
        return {"skipped_locked": True, "message": "An import run is already in progress."}

    source_list = sources if sources is not None else LIVE_IMPORT_SOURCES
    min_date, max_date = get_rolling_5yr_window()
    newly_published_ids: List[int] = []
    summary_rows: List[Dict[str, Any]] = []

    try:
        with get_session() as session:
            matcher = LocationMatcher(session)
            cat_by_name = {
                c.name.lower(): c.id for c in session.execute(select(Category)).scalars().all()
            }
            existing_urls = {
                _normalize_url(u)
                for u in session.execute(select(News.article_url)).scalars().all()
            }
            existing_titles = {
                _normalize_title(t)
                for t in session.execute(select(News.title).where(News.is_sample.is_(False))).scalars().all()
            }

        for src in source_list:
            started = utcnow()
            fetched = 0
            added = 0
            skipped = 0
            needs_loc = 0
            err_msg: Optional[str] = None

            try:
                if src["type"] == "rss":
                    raw_items = fetch_rss_items(src["url"], src.get("source_name", src["name"]))
                elif src["type"] == "gdelt":
                    raw_items = fetch_gdelt_items(
                        src["url"],
                        query=src.get("gdelt_query") or '(Malaysia OR Sabah OR Sarawak OR Selangor OR Johor OR Penang OR Perak OR Kedah OR Kelantan OR Terengganu OR Pahang OR Melaka OR "Kuala Lumpur" OR Putrajaya) sourcecountry:MY sourcelang:english',
                    )
                else:
                    raw_items = []
                fetched = len(raw_items)

                with get_session() as session:
                    for raw in raw_items:
                        url = _normalize_url(str(raw.get("url") or "").strip())
                        title = str(raw.get("title") or "").strip()
                        norm_title = _normalize_title(title)
                        if (
                            not title
                            or not is_valid_url(url)
                            or url in existing_urls
                            or (len(norm_title) >= 20 and norm_title in existing_titles)
                        ):
                            skipped += 1
                            continue

                        pub_date = raw.get("published_date")
                        if not isinstance(pub_date, date) or pub_date < min_date or pub_date > max_date:
                            skipped += 1
                            continue

                        src_name = str(raw.get("source_name") or src.get("source_name") or src["name"])[:120]
                        summary = clean_summary(title, raw.get("description") or "", src_name)

                        # Smart 5-stage automatic location finder with STRICT Malaysia-only gate:
                        # drops global/foreign/non-Malaysian news completely (never saved to map or rejected!)
                        match_res = matcher.smart_match(
                            title,
                            summary,
                            article_url=url,
                            source_name=src_name,
                            allow_web_read=True,
                            allow_geocode=True,
                        )
                        if match_res["is_foreign"] or not match_res.get("is_malaysia", True):
                            # Strictly drop non-Malaysian / global news — never store in DB!
                            skipped += 1
                            continue

                        if match_res["extracted_summary"]:
                            summary = match_res["extracted_summary"]

                        primary_name, sec_names, confidence = classify_categories(
                            title, summary, source_hint=f"{src['name']} {src.get('url', '')}"
                        )
                        primary_cat_id = cat_by_name.get(primary_name.lower()) or cat_by_name.get("other")
                        sec_cat_ids = [
                            cat_by_name[sn.lower()]
                            for sn in sec_names
                            if sn.lower() in cat_by_name and cat_by_name[sn.lower()] != primary_cat_id
                        ][:2]

                        loc = match_res["location"]
                        img_url = raw.get("image_url")
                        if not img_url and loc:
                            img_url = fetch_article_image(url, timeout=4)
                        now_ts = utcnow()
                        if loc:
                            news = News(
                                title=title[:300],
                                summary=summary,
                                published_date=pub_date,
                                primary_category_id=primary_cat_id,
                                district_id=loc["district_id"],
                                state_name=loc["state"],
                                place_name=loc["place_name"],
                                latitude=loc["latitude"],
                                longitude=loc["longitude"],
                                location_accuracy=loc["location_accuracy"],
                                source_name=src_name,
                                article_url=url,
                                image_url=img_url,
                                view_count=0,
                                is_sample=False,
                                classification_confidence=confidence,
                                status="published",
                                created_at=now_ts,
                                updated_at=now_ts,
                            )
                        else:
                            # Auto-reject Malaysian articles with no detectable district yet
                            # so they appear in the Admin date-sortable table for easy review/acceptance
                            news = News(
                                title=title[:300],
                                summary=summary,
                                published_date=pub_date,
                                primary_category_id=primary_cat_id,
                                district_id=None,
                                place_name=None,
                                latitude=None,
                                longitude=None,
                                location_accuracy=None,
                                source_name=src_name,
                                article_url=url,
                                image_url=img_url,
                                view_count=0,
                                is_sample=False,
                                classification_confidence=confidence,
                                status="rejected",
                                created_at=now_ts,
                                updated_at=now_ts,
                            )
                        news.tag_links = [NewsTag(category_id=cid) for cid in sec_cat_ids]

                        try:
                            with session.begin_nested():
                                session.add(news)
                                session.flush()
                            existing_urls.add(url)
                            if len(norm_title) >= 20:
                                existing_titles.add(norm_title)
                            if loc:
                                added += 1
                                newly_published_ids.append(news.id)
                            else:
                                needs_loc += 1
                        except IntegrityError:
                            skipped += 1

            except Exception as exc:
                err_msg = str(exc)[:400]

            finished = utcnow()
            with get_session() as session:
                log = ImportLog(
                    started_at=started,
                    finished_at=finished,
                    source=src["name"],
                    fetched_count=fetched,
                    added_count=added,
                    skipped_count=skipped,
                    needs_location_count=needs_loc,
                    error_message=err_msg,
                )
                session.add(log)

            summary_rows.append({
                "source": src["name"],
                "fetched_count": fetched,
                "added_count": added,
                "skipped_count": skipped,
                "needs_location_count": needs_loc,
                "error_message": err_msg,
            })

        if newly_published_ids and on_published:
            try:
                on_published(newly_published_ids)
            except Exception:
                pass

        return {
            "total_added": sum(r["added_count"] for r in summary_rows),
            "total_needs_location": sum(r["needs_location_count"] for r in summary_rows),
            "total_skipped": sum(r["skipped_count"] for r in summary_rows),
            "newly_published_ids": newly_published_ids,
            "sources": summary_rows,
        }
    finally:
        _IMPORT_LOCK.release()


def auto_detect_needs_location_queue(
    *,
    news_id: Optional[int] = None,
    reject_foreign: bool = True,
    on_published: Optional[Callable[[List[int]], None]] = None,
) -> Dict[str, Any]:
    """
    Re-read articles in the needs_location queue (headline, summary, and full webpage body),
    extract place names, geocode via OSM Nominatim + DOSM Point-in-Polygon, and automatically
    publish matched Malaysian articles onto the map.
    """
    published_ids: List[int] = []
    rejected_foreign = 0
    still_waiting = 0
    details: List[Dict[str, Any]] = []

    with get_session() as session:
        matcher = LocationMatcher(session)
        cat_by_name = {
            c.name.lower(): c.id for c in session.execute(select(Category)).scalars().all()
        }
        if news_id is not None:
            stmt = select(News).where(
                News.id == news_id,
                News.status.in_(("needs_location", "rejected")),
            )
        else:
            stmt = select(News).where(News.status == "needs_location").order_by(News.id.desc())
        rows = session.execute(stmt).scalars().all()

        for item in rows:
            res = matcher.smart_match(
                item.title,
                item.summary,
                article_url=None if item.is_sample else item.article_url,
                source_name=item.source_name,
                allow_web_read=not item.is_sample,
                allow_geocode=True,
            )

            if res["extracted_summary"]:
                item.summary = res["extracted_summary"]

            loc = res["location"]
            if loc:
                item.district_id = loc["district_id"]
                item.state_name = loc["state"]
                item.place_name = loc["place_name"]
                item.latitude = loc["latitude"]
                item.longitude = loc["longitude"]
                item.location_accuracy = loc["location_accuracy"]
                item.status = "published"
                item.created_at = utcnow()
                item.updated_at = utcnow()

                # Refresh classification if we extracted a richer article summary
                if res["extracted_summary"]:
                    pname, s_names, conf = classify_categories(item.title, item.summary, item.source_name)
                    if pname.lower() in cat_by_name:
                        item.primary_category_id = cat_by_name[pname.lower()]
                        item.classification_confidence = conf
                        item.tag_links.clear()
                        session.flush()
                        for sn in s_names[:2]:
                            scid = cat_by_name.get(sn.lower())
                            if scid and scid != item.primary_category_id:
                                item.tag_links.append(NewsTag(news_id=item.id, category_id=scid))

                published_ids.append(item.id)
                details.append({
                    "id": item.id,
                    "title": item.title,
                    "outcome": "published",
                    "place_name": loc["place_name"],
                    "district_name": loc["district_name"],
                    "state": loc["state"],
                    "method": res["method"],
                })
            elif (res["is_foreign"] or not res.get("is_malaysia", True)) and reject_foreign:
                # Strictly remove non-Malaysian / global news from the database completely
                item_id = item.id
                item_title = item.title
                session.delete(item)
                rejected_foreign += 1
                details.append({
                    "id": item_id,
                    "title": item_title,
                    "outcome": "deleted_foreign",
                    "reason": f"Removed non-Malaysian news ({res['foreign_reason']})",
                })
            else:
                # Keep unlocated Malaysian news in the Admin date-sortable Rejected table
                item.status = "rejected"
                item.updated_at = utcnow()
                still_waiting += 1
                details.append({
                    "id": item.id,
                    "title": item.title,
                    "outcome": "rejected_unlocated",
                    "reason": "No Malaysian district detected yet — kept in Admin Rejected table",
                })
        session.flush()

    if published_ids and on_published:
        try:
            on_published(published_ids)
        except Exception:
            pass

    return {
        "processed": len(details),
        "published_count": len(published_ids),
        "rejected_foreign_count": rejected_foreign,
        "still_waiting_count": still_waiting,
        "published_ids": published_ids,
        "details": details[:40],
    }
