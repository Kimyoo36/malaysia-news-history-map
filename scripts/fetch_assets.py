"""Download official Malaysia district GeoJSON boundaries and Leaflet vendor files."""
import json
import os
from pathlib import Path
import requests

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
VENDOR_DIR = ROOT / "static" / "vendor" / "leaflet"

GEOJSON_SOURCES = [
    (
        "dosm-malaysia/data-open",
        "https://raw.githubusercontent.com/dosm-malaysia/data-open/main/datasets/geodata/administrative_2_district.geojson",
    ),
    (
        "mptwaktusolat/jakim.geojson",
        "https://raw.githubusercontent.com/mptwaktusolat/jakim.geojson/master/malaysia.district.geojson",
    ),
    (
        "geoBoundaries MYS ADM2 simplified",
        "https://github.com/wmgeolab/geoBoundaries/raw/main/releaseData/gbOpen/MYS/ADM2/geoBoundaries-MYS-ADM2_simplified.geojson",
    ),
]

LEAFLET_FILES = {
    "leaflet.css": "https://unpkg.com/leaflet@1.9.4/dist/leaflet.css",
    "leaflet.js": "https://unpkg.com/leaflet@1.9.4/dist/leaflet.js",
}

MARKERCLUSTER_DIR = ROOT / "static" / "vendor" / "markercluster"
MARKERCLUSTER_FILES = {
    "MarkerCluster.css": "https://unpkg.com/leaflet.markercluster@1.5.3/dist/MarkerCluster.css",
    "MarkerCluster.Default.css": "https://unpkg.com/leaflet.markercluster@1.5.3/dist/MarkerCluster.Default.css",
    "leaflet.markercluster.js": "https://unpkg.com/leaflet.markercluster@1.5.3/dist/leaflet.markercluster.js",
}


def download_geojson():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    target = DATA_DIR / "malaysia_districts.geojson"
    for name, url in GEOJSON_SOURCES:
        try:
            print(f"Trying {name}: {url}")
            resp = requests.get(url, timeout=30)
            if resp.status_code == 200:
                data = resp.json()
                features = data.get("features", [])
                if len(features) >= 100:
                    target.write_text(json.dumps(data), encoding="utf-8")
                    sample_props = features[0].get("properties", {})
                    print(f"SUCCESS from {name}: {len(features)} features, size={len(resp.content):,} bytes")
                    print(f"Sample properties: {sample_props}")
                    return True
                else:
                    print(f"Too few features ({len(features)}) from {name}")
            else:
                print(f"HTTP {resp.status_code} from {name}")
        except Exception as exc:
            print(f"Failed {name}: {exc}")
    return False


def download_leaflet():
    VENDOR_DIR.mkdir(parents=True, exist_ok=True)
    for filename, url in LEAFLET_FILES.items():
        if (VENDOR_DIR / filename).exists():
            continue
        try:
            resp = requests.get(url, timeout=20)
            resp.raise_for_status()
            (VENDOR_DIR / filename).write_bytes(resp.content)
            print(f"Saved {filename} ({len(resp.content):,} bytes)")
        except Exception as exc:
            print(f"Failed to download {filename}: {exc}")

    MARKERCLUSTER_DIR.mkdir(parents=True, exist_ok=True)
    for filename, url in MARKERCLUSTER_FILES.items():
        if (MARKERCLUSTER_DIR / filename).exists():
            continue
        try:
            resp = requests.get(url, timeout=20)
            resp.raise_for_status()
            (MARKERCLUSTER_DIR / filename).write_bytes(resp.content)
            print(f"Saved {filename} ({len(resp.content):,} bytes)")
        except Exception as exc:
            print(f"Failed to download {filename}: {exc}")


if __name__ == "__main__":
    ok = (DATA_DIR / "malaysia_districts.geojson").exists() or download_geojson()
    download_leaflet()
    if not ok:
        raise SystemExit("Could not download Malaysia district GeoJSON.")
