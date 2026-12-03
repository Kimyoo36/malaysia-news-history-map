"""Download official SVG flags for all 16 Malaysian states & federal territories
into static/flags/ from Wikimedia Commons (idempotent, local offline-ready)."""
from pathlib import Path
import re
import time
import requests

ROOT = Path(__file__).resolve().parent.parent
FLAGS_DIR = ROOT / "static" / "flags"
FLAGS_DIR.mkdir(parents=True, exist_ok=True)

# Mapping: local_slug -> Wikimedia Commons File title
STATE_FLAGS = {
    "johor": "File:Flag_of_Johor.svg",
    "kedah": "File:Flag_of_Kedah.svg",
    "kelantan": "File:Flag_of_Kelantan.svg",
    "melaka": "File:Flag_of_Malacca.svg",
    "negeri_sembilan": "File:Flag_of_Negeri_Sembilan.svg",
    "pahang": "File:Flag_of_Pahang.svg",
    "perak": "File:Flag_of_Perak.svg",
    "perlis": "File:Flag_of_Perlis.svg",
    "pulau_pinang": "File:Flag_of_Penang_(Malaysia).svg",
    "sabah": "File:Flag_of_Sabah.svg",
    "sarawak": "File:Flag_of_Sarawak.svg",
    "selangor": "File:Flag_of_Selangor.svg",
    "terengganu": "File:Flag_of_Terengganu.svg",
    "kuala_lumpur": "File:Flag_of_Kuala_Lumpur,_Malaysia.svg",
    "putrajaya": "File:Flag_of_Putrajaya.svg",
    "labuan": "File:Flag_of_Labuan.svg",
}

HEADERS = {
    "User-Agent": "MalaysiaNewsHistoryMap/3.0 (https://github.com/Kimyoo36/malaysia-news-history-map; contact@malaysiamap.my)"
}


def fetch_all_flags():
    needed = {
        slug: title
        for slug, title in STATE_FLAGS.items()
        if not ((FLAGS_DIR / f"{slug}.svg").exists() and (FLAGS_DIR / f"{slug}.svg").stat().st_size > 120)
    }
    url_by_title = {}
    norm_map = {}
    if needed:
        titles = "|".join(needed.values())
        api_url = "https://commons.wikimedia.org/w/api.php"
        resp = requests.get(
            api_url,
            params={
                "action": "query",
                "titles": titles,
                "prop": "imageinfo",
                "iiprop": "url",
                "format": "json",
            },
            headers=HEADERS,
            timeout=20,
        )
        resp.raise_for_status()
        data = resp.json()
        norm_map = {n["from"]: n["to"] for n in data.get("query", {}).get("normalized", [])}
        for page in data.get("query", {}).get("pages", {}).values():
            t = page.get("title")
            ii = page.get("imageinfo") or []
            if t and ii and ii[0].get("url"):
                url_by_title[t] = ii[0]["url"]

    ok_cnt = 0
    missing = []
    for slug, orig_title in STATE_FLAGS.items():
        out_path = FLAGS_DIR / f"{slug}.svg"
        if out_path.exists() and out_path.stat().st_size > 200:
            ok_cnt += 1
            print(f"  [CACHED] {slug}.svg ({out_path.stat().st_size} bytes)")
            continue
        norm_title = norm_map.get(orig_title, orig_title.replace("_", " "))
        dl_url = url_by_title.get(norm_title) or url_by_title.get(orig_title)
        if not dl_url:
            missing.append((slug, orig_title))
            print(f"  [MISS]   {slug} ({orig_title})")
            continue
        r = requests.get(dl_url, headers=HEADERS, timeout=20)
        if r.status_code == 200 and b"<svg" in r.content[:1000].lower():
            out_path.write_bytes(r.content)
            ok_cnt += 1
            print(f"  [OK]     {slug}.svg ({len(r.content)} bytes)")
        else:
            missing.append((slug, f"HTTP {r.status_code}"))
            print(f"  [FAIL]   {slug} HTTP {r.status_code}")
        time.sleep(0.15)

    # Guarantee every SVG has an explicit viewBox so circular map pins scale cleanly in all browsers
    for svg_path in sorted(FLAGS_DIR.glob("*.svg")):
        txt = svg_path.read_text(encoding="utf-8", errors="ignore")
        m_svg = re.search(r"<svg\b[^>]*>", txt, re.I)
        if m_svg and "viewbox" not in m_svg.group(0).lower():
            mw = re.search(r'\bwidth=["\']([0-9.]+)', m_svg.group(0))
            mh = re.search(r'\bheight=["\']([0-9.]+)', m_svg.group(0))
            if mw and mh:
                tag_new = m_svg.group(0)[:-1] + f' viewBox="0 0 {mw.group(1)} {mh.group(1)}">'
                svg_path.write_text(txt.replace(m_svg.group(0), tag_new, 1), encoding="utf-8")
                print(f"  [VIEWBOX] Added viewBox to {svg_path.name}")

    print(f"\nDownloaded {ok_cnt}/16 official Malaysian state flags. Missing: {missing}")


if __name__ == "__main__":
    fetch_all_flags()
