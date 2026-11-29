"""Curated high-rated Malaysian Food, Tourism, and Culture & Heritage places across all 160 DOSM districts."""
from typing import Dict, List, Tuple

from scripts.places_data.peninsular_north_central import PLACES_NORTH_CENTRAL
from scripts.places_data.peninsular_south_east import PLACES_SOUTH_EAST
from scripts.places_data.sabah_labuan import PLACES_SABAH_LABUAN
from scripts.places_data.sarawak import PLACES_SARAWAK

# PlaceSpec: (place_type, name, rating, review_count, summary, highlights, best_time)
PlaceSpec = Tuple[str, str, float, int, str, str, str]

ALL_DISTRICT_PLACES: Dict[Tuple[str, str], List[PlaceSpec]] = {}
for _bucket in (PLACES_NORTH_CENTRAL, PLACES_SOUTH_EAST, PLACES_SABAH_LABUAN, PLACES_SARAWAK):
    ALL_DISTRICT_PLACES.update(_bucket)
