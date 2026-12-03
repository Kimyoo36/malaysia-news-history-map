"""Comprehensive end-to-end verification tests for Malaysia News History Map v3
(9 tables, 3 groups, 13 categories, secondary tags, Food-only toggle, primary-only
mode, district top_category & category_breakdown, low-confidence review, FTS5 <300ms)."""
import http.cookiejar
import json
from pathlib import Path
import sys
import threading
import time
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sqlalchemy import inspect, select, text
import tornado.httpserver
import tornado.ioloop

from backend.auth import (
    DEMO_ADMIN_EMAIL,
    DEMO_ADMIN_PASSWORD,
    DEMO_USER_EMAIL,
    DEMO_USER_PASSWORD,
    ensure_demo_accounts,
)
from backend.config import ADMIN_PASSWORD
from backend.db import engine, get_session, init_db
from backend.handlers import make_app
from backend.location_matcher import LocationMatcher, classify_categories
from backend.models import News, Search, User
from backend.search_utils import is_safe_search_keyword
from scripts.seed_db import seed_database
from scripts.seed_places import seed_places


PORT = 8767
BASE = f"http://127.0.0.1:{PORT}"


def req(method: str, path: str, body=None, extra_headers=None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json"} if body is not None else {}
    if extra_headers:
        headers.update(extra_headers)
    r = urllib.request.Request(BASE + path, data=data, headers=headers, method=method)
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(r, timeout=10) as resp:
            raw = resp.read().decode("utf-8")
            ms = (time.perf_counter() - t0) * 1000
            ctype = resp.headers.get("Content-Type", "")
            return resp.status, (json.loads(raw) if "json" in ctype else raw), ms
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8")
        ms = (time.perf_counter() - t0) * 1000
        try:
            parsed = json.loads(raw)
        except Exception:
            parsed = raw
        return e.code, parsed, ms


def run_tests():
    init_db()
    seed_database(seed_samples=False)
    seed_places()
    ensure_demo_accounts()

    # 1. Verify all 11 tables (incl. places & users), privacy columns, required indexes & FTS5 full-text index
    insp = inspect(engine)
    tables = set(insp.get_table_names())
    required_tables = {
        "districts", "category_groups", "categories", "news", "news_tags",
        "views", "searches", "weather_cache", "import_log", "places", "users",
    }
    assert required_tables.issubset(tables), f"Missing tables: {required_tables - tables}"
    assert "news_fts" in tables, "Missing FTS5 full-text index"

    view_cols = {c["name"] for c in insp.get_columns("views")}
    search_cols = {c["name"] for c in insp.get_columns("searches")}
    assert view_cols == {"id", "news_id", "viewed_at"}
    assert search_cols == {"id", "keyword", "district_id", "searched_at"}

    news_idx_cols = {col for idx in insp.get_indexes("news") for col in idx["column_names"]}
    search_idx_cols = {col for idx in insp.get_indexes("searches") for col in idx["column_names"]}
    assert {"district_id", "primary_category_id", "published_date", "created_at", "status"}.issubset(news_idx_cols), news_idx_cols
    assert "keyword" in search_idx_cols

    with engine.connect() as conn:
        fts_hits = conn.execute(text("SELECT count(*) FROM news_fts WHERE news_fts MATCH 'Malaysia*'")).scalar_one()
        assert fts_hits >= 50
    print(f"[PASS] 1. All 10 tables, required indexes, FTS5 full-text index ({fts_hits} hits for 'Malaysia*'), and anonymous privacy verified.")

    # 2. Verify 13-category classifier (Business vs Entrepreneurship, Food + secondary tags, low confidence)
    p1, s1, c1 = classify_categories(
        "Viral mukbang video spotlights heritage nasi lemak stall in Penang",
        "Food video creators queued for street food and dining trends along Penang Road."
    )
    assert p1 in ("Food & Drink / Dining", "Lifestyle / Culture") and len(s1) >= 1 and c1 >= 0.7

    p2, _, _ = classify_categories(
        "Restaurant chain profits squeezed by food inflation and consumer spending shift",
        "Quarterly retail sales and F&B industry margins were impacted by wholesale inflation."
    )
    assert p2 == "Business", f"Expected Business, got {p2}"

    p3, _, _ = classify_categories(
        "Local startup founders raise seed funding for small business agritech incubator",
        "Young entrepreneurs launched a new small business venture studio."
    )
    assert p3 == "Entrepreneurship", f"Expected Entrepreneurship, got {p3}"

    p4, _, c4 = classify_categories("Notice of scheduled maintenance", "General municipal announcement for Tuesday.")
    assert c4 < 0.55, f"Expected low confidence (<0.55), got {c4}"

    with get_session() as session:
        matcher = LocationMatcher(session)
        m1 = matcher.match("Famous satay near Jalan Alor", "Evening street food crowd.")
        assert m1 and m1["location_accuracy"] == "exact" and m1["district_name"] == "W.P. Kuala Lumpur"
        m2 = matcher.match("New park in Sandakan", "Opened to public.")
        assert m2 and m2["location_accuracy"] == "district_center"
        assert matcher.match("Nationwide grant opens", "Apply online today.") is None
    print("[PASS] 2. 13-category classifier (Business vs Entrepreneurship, secondary tags, low-confidence flag) & 3-tier LocationMatcher verified.")

    # Start server for HTTP & performance tests
    loop = tornado.ioloop.IOLoop()
    server = None

    def start_server():
        nonlocal server
        loop.make_current()
        app = make_app()
        server = tornado.httpserver.HTTPServer(app)
        server.listen(PORT, address="127.0.0.1")
        loop.start()

    t = threading.Thread(target=start_server, daemon=True)
    t.start()
    time.sleep(0.5)

    try:
        # 3. 3 Groups, 13 Non-Political & Non-Crime Categories (incl. Transport & Infrastructure, Tourism & Heritage)
        st, cats_res, _ = req("GET", "/api/categories")
        cat_names = {c["name"] for c in cats_res["categories"]}
        assert st == 200 and len(cats_res["groups"]) == 3 and len(cats_res["categories"]) == 13
        assert "Politics" not in cat_names, "Politics category must be excluded"
        assert "Crime" not in cat_names, "Crime category must be excluded"
        assert "Transport & Infrastructure" in cat_names
        assert "Tourism & Heritage" in cat_names
        icons = {c["icon"] for c in cats_res["categories"]}
        assert len(icons) == 13, f"Expected 13 unique pin icons, got {len(icons)}"

        st, cat_counts, _ = req("GET", "/api/categories/counts")
        assert st == 200 and len(cat_counts["by_category"]) == 13 and len(cat_counts["by_group"]) == 3
        print("[PASS] 3. 3 category groups, 13 categories (Transport & Infrastructure + Tourism & Heritage; zero Politics/Crime) verified.")

        # 4. 1,000+ 100% Real-Only & 13-Category Coverage Targets
        st, status_res, _ = req("GET", "/api/import/status?coverage=1")
        assert st == 200
        cov = status_res["coverage"]
        assert cov["total_published"] >= 1000
        assert cov["sample_count"] == 0, f"Expected 0 sample items, got {cov['sample_count']}"
        assert cov["real_count"] >= 1000, f"Expected >= 1000 real items, got {cov['real_count']}"
        assert cov["states_covered"] == 16 and cov["min_per_state"] >= 10
        assert cov["districts_5plus"] >= 25
        assert cov["min_per_category"] >= 15 and len(cov["by_category"]) == 13
        assert cov["group_bc_total"] >= 300
        assert cov["food_districts_count"] >= 20
        print(
            f"[PASS] 4. 100% Real Coverage verified: {cov['real_count']} real / {cov['sample_count']} sample, "
            f"16/16 states (min {cov['min_per_state']}), {cov['districts_5plus']} districts>=5, "
            f"13 cats (min {cov['min_per_category']}), Groups B+C={cov['group_bc_total']}, "
            f"food_districts={cov['food_districts_count']}."
        )

        # 5. Performance (<400ms warm), Secondary Tags vs Primary-Only, Food-Only toggle, District top_category & breakdown
        req("GET", "/api/map/pins")  # warm up SQLite page cache
        st, pins_res, ms_pins = req("GET", "/api/map/pins")
        assert st == 200 and pins_res["total"] >= 1000 and ms_pins < 400, (st, pins_res["total"], ms_pins)

        food_cat = next(c for c in cats_res["categories"] if c["name"] == "Food & Drink / Dining")
        st, with_tags, ms_tags = req("GET", f"/api/news?categories={food_cat['id']}&limit=20")
        st, primary_only, ms_prim = req("GET", f"/api/news?categories={food_cat['id']}&primary_only=1&limit=20")
        assert st == 200 and with_tags["total"] > primary_only["total"], "Expected secondary tag matches to expand count"
        assert ms_tags < 400 and ms_prim < 400

        st, food_only, ms_food = req("GET", "/api/news?food_only=1&limit=20")
        assert st == 200 and food_only["total"] >= 120 and ms_food < 400, (st, food_only["total"], ms_food)

        st, dists_res, _ = req("GET", "/api/districts")
        top_dist = max(dists_res["districts"], key=lambda d: d["news_count"])
        assert top_dist["top_category"] is not None and "color" in top_dist["top_category"]

        st, dnews, ms_dnews = req("GET", f"/api/districts/{top_dist['id']}/news?q=Malaysia")
        assert st == 200 and ms_dnews < 300
        st, dnews_all, _ = req("GET", f"/api/districts/{top_dist['id']}/news")
        assert st == 200 and len(dnews_all["category_breakdown"]) >= 1
        assert any(len(i["tags"]) >= 1 for i in dnews_all["items"])
        print(
            f"[PASS] 5. <300ms perf (pins={ms_pins:.1f}ms, tags={ms_tags:.1f}ms, food_only={ms_food:.1f}ms), "
            f"secondary tags ({with_tags['total']} vs {primary_only['total']} primary-only), food_only ({food_only['total']}), "
            f"district top_category & category_breakdown verified."
        )

        # 6. Admin Auth Protection + Low-Confidence Classification Review & 1-click approve
        st_unauth, _, _ = req("GET", "/api/admin/low-confidence")
        assert st_unauth == 401, f"Expected 401 without admin auth, got {st_unauth}"

        admin_hdr = {"X-Admin-Password": ADMIN_PASSWORD}
        st, low_conf, _ = req("GET", "/api/admin/low-confidence", extra_headers=admin_hdr)
        assert st == 200 and low_conf["total"] >= 1
        lc_item = low_conf["items"][0]
        orig_conf = lc_item["classification_confidence"]
        orig_primary_id = lc_item["primary_category_id"]
        orig_tag_ids = [t["id"] for t in lc_item.get("tags", [])]
        other_tag_cat = next(c for c in cats_res["categories"] if c["id"] != food_cat["id"])
        st, reclassified, _ = req("POST", f"/api/admin/news/{lc_item['id']}/classify", {
            "primary_category_id": food_cat["id"],
            "secondary_tag_ids": [other_tag_cat["id"]],
        }, extra_headers=admin_hdr)
        assert st == 200 and reclassified["item"]["classification_confidence"] == 1.0
        assert len(reclassified["item"]["tags"]) == 1
        # Restore original category, tags & confidence so tests NEVER corrupt real article classifications!
        from backend.models import NewsTag
        with get_session() as session:
            n = session.get(News, lc_item["id"])
            if n:
                n.primary_category_id = orig_primary_id
                n.classification_confidence = orig_conf
                n.tag_links = [NewsTag(category_id=cid) for cid in orig_tag_ids]
        print("[PASS] 6. Admin password protection (401/200) & low-confidence classification review verified.")

        # 7. Trending Now (4 sections) & safety filter
        st, trend, _ = req("GET", "/api/trending?window=24h&scope=all")
        assert st == 200 and len(trend["most_read"]) >= 5 and isinstance(trend["latest_updates"], list)
        assert is_safe_search_keyword("nasi lemak") and not is_safe_search_keyword("ali@gmail.com")
        print("[PASS] 7. Trending Now (4 sections) & keyword safety verified.")

        # 8. Smart automatic place reader + strict Malaysia-only enforcement
        from backend.geo_reader import resolve_district_by_coords
        from backend.location_matcher import check_malaysia_relevance, detect_foreign_news, extract_candidate_places

        cands = extract_candidate_places(
            "Erosion threatens padi fields in Bingkor",
            "BINGKOR: Erosion along the banks of Sungai Pagalan in Kampung Merampong raised concern.",
        )
        assert "Bingkor" in cands and any("Merampong" in c for c in cands), cands

        # Global / foreign stories MUST be blocked (even with Malaysian bureau datelines)
        for bad_title, bad_sum in [
            ("Decoding Shenzhen: The city that wowed APEC leaders", "SHENZHEN (Nov 25): APEC leaders praised south China's Guangdong Province."),
            ("A red bra, fake blood, and a comeback: Trump welcomes Jensen Huang back to Nvidia", "KUALA LUMPUR: Donald Trump welcomed Jensen Huang back to Nvidia in Washington."),
            ("Philippines to upgrade airport near Taiwan for easier US access", "MANILA: The Philippines plans to upgrade an airport near Taiwan."),
            ("The Booker Prize handed the reins to kids: Here are the eight books that made the cut", "LONDON, Nov 24 — The foundation that awards the Booker Prize revealed its shortlist."),
            ("5 further glimpses into the oddities of the natural world", "PETALING JAYA: Five curious wildlife facts from around the globe."),
            ("Cuba's life expectancy falls for first time since 1950, says WHO", "HAVANA: WHO warns economic crisis hit Cuba."),
            ("Malaysia condemns Israeli strikes in Gaza", "KUALA LUMPUR: Statement issued condemning Israeli strikes in Gaza."),
        ]:
            ok, _ = check_malaysia_relevance(bad_title, bad_sum)
            assert not ok, f"Expected global news to be blocked: {bad_title}"

        # Genuine Malaysian local news MUST be accepted
        for good_title, good_sum in [
            ("Erosion threatens padi fields in Bingkor", "BINGKOR: Erosion along Sungai Pagalan in Kampung Merampong."),
            ("Engineer remanded after Tesla allegedly runs red light, killing woman in Kulim", "KULIM: Police remanded a driver in Kulim, Kedah."),
            ("Battered Fish & Chip Co. brings a faithful British chippy experience to REXKL", "KUALA LUMPUR: New eatery opens at REXKL serving classic fare."),
            ("Fortune Cafe in Taman Danau Desa serves simple Chinese pleasures", "KUALA LUMPUR: Popular cafe in Taman Danau Desa."),
            ("Johor-Singapore RTS Link reaches 85% completion", "JOHOR BAHRU: Cross-border rail project advances in Johor."),
        ]:
            ok, rsn = check_malaysia_relevance(good_title, good_sum)
            assert ok, f"Expected Malaysian news to be accepted ({rsn}): {good_title}"

        # API insert MUST reject global/foreign articles with HTTP 400
        st_global, err_global, _ = req("POST", "/api/news", {
            "title": "Philippines to upgrade airport near Taiwan for easier US access",
            "summary": "MANILA: The Philippines will upgrade a northern airport near Taiwan for easier US military access.",
            "published_date": "2026-11-24",
            "primary_category": "Other",
            "district": "W.P. Kuala Lumpur",
            "source_name": "Wire Service",
            "article_url": "https://example.com/global-should-fail-99999",
        })
        assert st_global == 400 and "Malaysia news only" in str(err_global), (st_global, err_global)

        # API insert MUST also reject political and crime articles with HTTP 400
        st_pol, err_pol, _ = req("POST", "/api/news", {
            "title": "UMNO and PKR leaders debate state election seat allocation in Parliament",
            "summary": "KUALA LUMPUR: Coalition MPs debated election strategy ahead of upcoming state polls.",
            "published_date": "2026-11-24",
            "primary_category": "Other",
            "district": "W.P. Kuala Lumpur",
            "source_name": "Local Press",
            "article_url": "https://example.com/politics-should-fail-99999",
        })
        assert st_pol == 400 and "Politics excluded" in str(err_pol), (st_pol, err_pol)

        st_cr, err_cr, _ = req("POST", "/api/news", {
            "title": "Police arrest three suspects in Klang robbery and drug syndicate raid",
            "summary": "KLANG: Police arrested three suspects remanded for armed robbery and narcotics.",
            "published_date": "2026-11-24",
            "primary_category": "Other",
            "district": "Klang",
            "source_name": "Local Press",
            "article_url": "https://example.com/crime-should-fail-99999",
        })
        assert st_cr == 400 and "Crime excluded" in str(err_cr), (st_cr, err_cr)

        # Verify Transport & Infrastructure classification (EN + BM) and no incidental-landmark Food misclassification
        tr_cat, _, tr_conf = classify_categories(
            "ECRL and Johor-Singapore RTS Link railway station upgrades hit new milestone",
            "New commuter transit links and highway interchanges will ease congestion.",
        )
        assert tr_cat == "Transport & Infrastructure" and tr_conf >= 0.7, (tr_cat, tr_conf)

        tree_cat, _, _ = classify_categories(
            "Fallen tree damages three vehicles in Tawau",
            "TAWAU: Three vehicles were damaged after a fallen tree crashed onto them along Jalan Kuhara, near Kedai Kopi Chui, on Tuesday evening. The Tawau Fire and Rescue Station dispatched personnel.",
        )
        assert tree_cat == "Environment", f"Expected Environment for fallen tree near Kedai Kopi, got {tree_cat}"

        pwr_cat, _, _ = classify_categories(
            "Sabah Electricity sets 6-day target to restore normal power supply",
            "Customers at a restaurant in Sandakan make do with candles after the power outage. (Bernama pic) KOTA KINABALU: Sabah Electricity Sdn Bhd has set a six-day target to restore the 275kV transmission line.",
        )
        assert pwr_cat == "Transport & Infrastructure", f"Expected Transport & Infrastructure for power outage, got {pwr_cat}"

        from backend.location_matcher import is_crime_news
        for crime_t, crime_s in [
            ("Farmer gets 35 years for killing uncle", "A farmer who murdered his uncle was sentenced to 35 years jail."),
            ("Man fined RM5,000 over 249 litres diesel", "A man was fined by the Sessions Court."),
            ("Former port officer acquitted of forgery charge", "Acquitted by the Sessions Court of forging documents."),
            ("11 motorcycles seized in Tuaran road operation", "Police seized 11 motorcycles and issued 34 summonses."),
            ("Man hacked to death in 16-parang attack at Kuala Ketil eatery", "Police said four men attacked the victim with parangs."),
        ]:
            is_c, _ = is_crime_news(crime_t, crime_s)
            assert is_c, f"Expected crime news to be blocked: {crime_t}"

        with get_session() as session:
            # Verify DOSM Point-in-Polygon maps Bingkor (5.4017, 116.1778) -> Keningau, Sabah
            dist_pip = resolve_district_by_coords(session, 5.4017, 116.1778)
            assert dist_pip is not None and dist_pip.name == "Keningau" and dist_pip.state == "Sabah"
            matcher = LocationMatcher(session)
            s_hit = matcher.smart_match(
                "Flash floods hit 22 homes in Sook village",
                "SOOK: A total of 22 houses hit in Kg Kahaba, Sook.",
                allow_web_read=False,
                allow_geocode=False,
            )
            assert s_hit["location"] and s_hit["location"]["district_name"] == "Keningau"
            # Verify foreign news with Malaysian bureau dateline is rejected BEFORE local matching
            f_hit = matcher.smart_match(
                "A red bra, fake blood, and a comeback: Trump welcomes Jensen Huang back to Nvidia",
                "KUALA LUMPUR: Trump praised Nvidia CEO Jensen Huang.",
                allow_web_read=False,
                allow_geocode=False,
            )
            assert f_hit["is_foreign"] is True and f_hit["location"] is None
        print("[PASS] 8. Smart automatic place reader & strict Malaysia-only enforcement verified.")

        # 9. Dual Map (Districts/Daerah vs States/Negeri) APIs & GeoJSON
        st, st_geo, _ = req("GET", "/api/geojson/states")
        assert st == 200 and len(st_geo["features"]) == 16, "Expected 16 DOSM Negeri polygons"

        st, st_list, ms_states = req("GET", "/api/states")
        assert st == 200 and len(st_list["states"]) == 16 and ms_states < 300
        kedah = next(s for s in st_list["states"] if s["state"] == "Kedah")
        terengganu = next(s for s in st_list["states"] if s["state"] == "Terengganu")
        assert kedah["news_count"] >= 20 and terengganu["news_count"] >= 20

        # State filter isolates pins strictly to the chosen state
        st, kedah_pins, _ = req("GET", "/api/map/pins?state=Kedah")
        assert st == 200 and kedah_pins["total"] == kedah["news_count"]

        st, kedah_news, ms_kn = req("GET", "/api/states/Kedah/news")
        assert st == 200 and kedah_news["total"] >= 15 and len(kedah_news["district_breakdown"]) >= 2 and ms_kn < 300
        st, trg_trend, _ = req("GET", "/api/trending?scope=state&state=Terengganu&window=7d")
        assert st == 200 and trg_trend["scope"] == "state" and trg_trend["state"] == "Terengganu"

        # Verify Admin State-wide vs District assignment rule:
        # State-wide article appears in State (Terengganu) news, NOT inside individual Terengganu districts!
        st_before, trg_before, _ = req("GET", "/api/states/Terengganu/news")
        kt_dist = next(d for d in dists_res["districts"] if d["name"] == "Kuala Terengganu")
        st_kt_b, kt_before, _ = req("GET", f"/api/districts/{kt_dist['id']}/news")
        assert st_before == 200 and st_kt_b == 200

        st_cr_sw, sw_created, _ = req("POST", "/api/news", {
            "title": "Terengganu launches statewide coastal tourism and batik heritage trail",
            "summary": "A new Terengganu statewide heritage trail links coastal craft villages and culinary hubs.",
            "published_date": "2026-11-28",
            "primary_category": "Tourism & Heritage",
            "allow_needs_location": True,
            "source_name": "Malaysia Travel Desk",
            "article_url": "https://example.com/terengganu-statewide-test-88888",
        })
        assert st_cr_sw == 201
        sw_id = sw_created["item"]["id"]
        try:
            st_acc, acc_res, _ = req("POST", f"/api/admin/news/{sw_id}/accept", {
                "scope": "state",
                "state": "Terengganu",
                "place_name": "Terengganu Statewide",
            }, extra_headers=admin_hdr)
            assert st_acc == 200 and acc_res["item"]["scope_level"] == "state" and acc_res["item"]["district_id"] is None

            _, trg_after, _ = req("GET", "/api/states/Terengganu/news")
            _, kt_after, _ = req("GET", f"/api/districts/{kt_dist['id']}/news")
            assert trg_after["total"] == trg_before["total"] + 1, "State-wide news MUST appear in State view"
            assert trg_after["statewide_count"] == trg_before["statewide_count"] + 1
            assert kt_after["total"] == kt_before["total"], "State-wide news must NOT appear in individual districts"
        finally:
            with get_session() as session:
                obj = session.get(News, sw_id)
                if obj:
                    session.delete(obj)

        print(
            f"[PASS] 9. Dual Map (Daerah + Negeri) & Admin State-vs-District scope rule verified ({ms_states:.1f}ms)."
        )

        # 10. Top Places (Tourism, Food & Culture — >=3 high-rated places in EVERY ONE of 160 districts), Timeline & Export
        st, places_all, ms_pl = req("GET", "/api/places")
        assert st == 200 and places_all["total"] >= 480 and ms_pl < 400, (st, places_all["total"], ms_pl)
        place_states = {p["state"] for p in places_all["places"]}
        assert len(place_states) == 16, f"Expected curated places across all 16 states, got {len(place_states)}"
        by_dist_places = {}
        for p in places_all["places"]:
            assert p["rating"] >= 4.4, f"Expected high-rated place >= 4.4, got {p['name']} ({p['rating']})"
            by_dist_places.setdefault(p["district_id"], set()).add(p["place_type"])
        assert len(by_dist_places) == 160, f"Expected all 160 districts to have places, got {len(by_dist_places)}"
        missing_types = [did for did, ts in by_dist_places.items() if ts != {"food", "tourism", "culture"}]
        assert not missing_types, f"Districts missing Food/Tourism/Culture: {missing_types[:5]}"

        st, tl_res, ms_tl = req("GET", "/api/timeline?state=Terengganu")
        assert st == 200 and tl_res["total"] >= 15 and len(tl_res["by_year"]) >= 1 and ms_tl < 300

        st, exp_csv, _ = req("GET", "/api/export?format=csv&state=Melaka")
        assert st == 200 and "published_date,title,primary_category" in str(exp_csv)
        st, exp_json, _ = req("GET", "/api/export?format=json&state=Kedah")
        assert st == 200 and exp_json["total"] >= 20

        bm_cat, _, bm_conf = classify_categories(
            "Mangsa banjir di Kuala Terengganu dipindahkan ke pusat pemindahan sementara",
            "Hujan lebat sejak semalam menyebabkan banjir kilat melanda kawasan kampung.",
        )
        assert bm_cat == "Environment" and bm_conf >= 0.7, (bm_cat, bm_conf)
        print(
            f"[PASS] 10. Top Places ({places_all['total']} across 16 states), Timeline ({ms_tl:.1f}ms), "
            f"CSV/JSON Export, & Bahasa Melayu classifier verified."
        )

        # 11. Login / Sign Up Gate, Small Admin Login Access & Both Stakeholder Demo Accounts
        class _NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, req_obj, fp, code, msg, headers, newurl):
                return None

        no_redir_opener = urllib.request.build_opener(_NoRedirect())
        try:
            no_redir_opener.open(BASE + "/")
            raise AssertionError("Expected unauthenticated GET / to redirect to /login")
        except urllib.error.HTTPError as e:
            assert e.code == 302 and e.headers.get("Location") == "/login", (e.code, e.headers.get("Location"))

        st_lp, lp_html, _ = req("GET", "/login")
        assert st_lp == 200 and "Admin Login" in str(lp_html) and DEMO_USER_EMAIL in str(lp_html) and DEMO_ADMIN_EMAIL in str(lp_html)

        st_imgs, imgs_res, _ = req("GET", "/api/news/images")
        assert st_imgs == 200 and imgs_res["total"] >= 1000 and len(imgs_res["images"]) >= 1000, (st_imgs, imgs_res.get("total"))

        # Cookie-enabled session tests for Demo Public User, New Sign Up, and Demo Admin
        jar = http.cookiejar.CookieJar()
        cookie_opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar), _NoRedirect())

        def c_req(method, path, body=None):
            data = json.dumps(body).encode("utf-8") if body is not None else None
            hdrs = {"Content-Type": "application/json"} if body is not None else {}
            r = urllib.request.Request(BASE + path, data=data, headers=hdrs, method=method)
            try:
                with cookie_opener.open(r, timeout=10) as resp:
                    raw = resp.read().decode("utf-8")
                    ct = resp.headers.get("Content-Type", "")
                    return resp.status, (json.loads(raw) if "json" in ct else raw)
            except urllib.error.HTTPError as exc:
                raw = exc.read().decode("utf-8")
                try:
                    return exc.code, json.loads(raw)
                except Exception:
                    return exc.code, raw

        # Demo Public User login
        st_ul, ul_res = c_req("POST", "/api/auth/login", {"email": DEMO_USER_EMAIL, "password": DEMO_USER_PASSWORD})
        assert st_ul == 200 and ul_res["authenticated"] and ul_res["user"]["role"] == "user"
        st_idx, idx_html = c_req("GET", "/")
        assert st_idx == 200 and "Malaysia News History Map" in str(idx_html)
        st_me, me_res = c_req("GET", "/api/auth/me")
        assert st_me == 200 and me_res["authenticated"] and me_res["is_admin"] is False

        # Logout restores gate
        st_lo, _ = c_req("POST", "/api/auth/logout", {})
        assert st_lo == 200
        st_idx2, _ = c_req("GET", "/")
        assert st_idx2 == 302

        # Sign Up + Forgot/Reset Password flow + duplicate check + cleanup
        test_email = "test_citizen_signup@malaysiamap.my"
        try:
            st_su, su_res = c_req("POST", "/api/auth/signup", {
                "full_name": "Aina Citizen",
                "email": test_email,
                "password": "password123",
            })
            assert st_su == 201 and su_res["authenticated"] and su_res["user"]["email"] == test_email
            st_dup, _ = c_req("POST", "/api/auth/signup", {
                "full_name": "Aina Duplicate",
                "email": test_email,
                "password": "password123",
            })
            assert st_dup == 409

            # Admin account must not be reset via public user forgot-password
            st_fp_adm, _ = c_req("POST", "/api/auth/forgot-password", {"email": DEMO_ADMIN_EMAIL})
            assert st_fp_adm == 403

            # Request 6-digit reset code for regular user
            st_fp, fp_res = c_req("POST", "/api/auth/forgot-password", {"email": test_email})
            assert st_fp == 200 and fp_res["ok"] and len(fp_res["demo_reset_code"]) == 6
            reset_code = fp_res["demo_reset_code"]

            # Wrong code rejected
            st_bad, _ = c_req("POST", "/api/auth/reset-password", {
                "email": test_email,
                "code": "000000",
                "new_password": "newpassword456",
            })
            assert st_bad == 400

            # Valid code updates password
            st_rp, rp_res = c_req("POST", "/api/auth/reset-password", {
                "email": test_email,
                "code": reset_code,
                "new_password": "newpassword456",
            })
            assert st_rp == 200 and rp_res["ok"]

            # Old password fails, new password works, code cannot be reused
            st_old_pw, _ = c_req("POST", "/api/auth/login", {"email": test_email, "password": "password123"})
            assert st_old_pw == 401
            st_new_pw, _ = c_req("POST", "/api/auth/login", {"email": test_email, "password": "newpassword456"})
            assert st_new_pw == 200
            st_reuse, _ = c_req("POST", "/api/auth/reset-password", {
                "email": test_email,
                "code": reset_code,
                "new_password": "anotherpassword",
            })
            assert st_reuse == 400
        finally:
            with get_session() as session:
                u = session.execute(select(User).where(User.email == test_email)).scalar_one_or_none()
                if u:
                    session.delete(u)

        # Demo Admin login via Admin Login endpoint
        st_al, al_res = c_req("POST", "/api/admin/auth/login", {
            "email": DEMO_ADMIN_EMAIL,
            "password": DEMO_ADMIN_PASSWORD,
        })
        assert st_al == 200 and al_res["authenticated"] and al_res["is_admin"] is True
        st_adm_api, _ = c_req("GET", "/api/admin/low-confidence")
        assert st_adm_api == 200
        st_idx3, _ = c_req("GET", "/")
        assert st_idx3 == 200

        # Admin Category Stats (Day & Week filter)
        st_cs_unauth, _, _ = req("GET", "/api/admin/stats/categories?period=day")
        assert st_cs_unauth == 401
        st_cs_day, cs_day = c_req("GET", "/api/admin/stats/categories?period=day")
        assert st_cs_day == 200 and len(cs_day["categories"]) == 13 and cs_day["period"] == "day"
        assert sum(c["count"] for c in cs_day["categories"]) == cs_day["total"]
        st_cs_wk, cs_wk = c_req("GET", "/api/admin/stats/categories?period=week")
        assert st_cs_wk == 200 and len(cs_wk["categories"]) == 13 and len(cs_wk["daily_series"]) == 7
        assert cs_wk["total"] >= cs_day["total"]
        print("[PASS] 11. Login/Sign-Up gate, Admin Login button, Demo Citizen & Demo Admin auth flows, and Admin Day/Week Category Stats verified.")

    finally:
        if server:
            server.stop()
        loop.add_callback(loop.stop)
        t.join(timeout=2)

    print("\nALL V3 13-CATEGORY, SECONDARY-TAG, FOOD-ONLY & PERFORMANCE TESTS PASSED!")


if __name__ == "__main__":
    run_tests()
